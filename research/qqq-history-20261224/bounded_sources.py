"""Persistent per-phase acquisition budget, shared across sequential steps."""
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from urllib.parse import urlparse
from datetime import datetime,timezone
import hashlib,json

ROOT=Path(__file__).resolve().parent

class BoundedSources:
    def __init__(self,inputs,phase,budget=8):
        if not 1<=budget<=8:raise ValueError('Maximum eight source requests per phase')
        self.inputs=Path(inputs).resolve();self.phase=phase
        self.path=ROOT/'results/request-ledger.json'
        self.ledger=json.loads(self.path.read_bytes())
        batches=self.ledger.setdefault('acquisition_batches',[])
        matching=[b for b in batches if b.get('phase')==phase]
        if len(matching)>1:raise ValueError('Ambiguous phase budget')
        if matching:
            self.batch=matching[0]
            if self.batch['request_budget']!=budget:raise ValueError('Do not expand an existing phase budget')
        else:
            self.batch={'phase':phase,'request_budget':budget,'external_requests':0,
                        'requests':[],'cache_reused':[],'deferred':[],'status':'RUNNING'}
            batches.append(self.batch)
        self.blocked={p for b in batches for p in b.get('blocked_providers',[])}
        self.attempted={r['url'] for b in batches for r in b.get('requests',[])}
        self.save()

    def save(self):
        tmp=self.path.with_suffix('.tmp');tmp.write_text(json.dumps(self.ledger,ensure_ascii=False,indent=2)+'\n');tmp.replace(self.path)
        (ROOT/f'results/acquisition-{self.phase}.json').write_text(json.dumps(self.batch,ensure_ascii=False,indent=2)+'\n')

    def fetch(self,url,relative_path,kind='financial',provider='SEC'):
        parsed=urlparse(url)
        if parsed.scheme!='https' or parsed.hostname not in ('data.sec.gov','www.sec.gov'):
            raise ValueError('Only the reviewed public SEC hosts are allowed')
        target=self.inputs/relative_path
        if not target.resolve().is_relative_to(self.inputs):raise ValueError('Cache path escaped inputs')
        if target.exists():
            raw=target.read_bytes();meta=target.with_suffix(target.suffix+'.meta.json')
            if (not meta.exists() or json.loads(meta.read_bytes()).get('sha256')!=hashlib.sha256(raw).hexdigest()
                or json.loads(meta.read_bytes()).get('url')!=url):
                raise ValueError('Existing source lacks matching integrity metadata')
            if not any(r.get('url')==url and r.get('sha256')==hashlib.sha256(raw).hexdigest() for r in self.batch['cache_reused']):
                self.batch['cache_reused'].append({'url':url,'path':relative_path,'sha256':hashlib.sha256(raw).hexdigest()})
            self.save();return raw
        reason=('PROVIDER_STOPPED' if provider in self.blocked else 'PREVIOUS_ATTEMPT_NO_RETRY' if url in self.attempted else
                'PHASE_REQUEST_BUDGET' if self.batch['external_requests']>=self.batch['request_budget'] else None)
        if reason:
            self.batch['deferred'].append({'url':url,'reason':reason});self.save();return None
        record={'url':url,'provider':provider,'kind':kind,'attempts':1,
                'started_at':datetime.now(timezone.utc).isoformat(),'status':'STARTED_NO_AUTOMATIC_RETRY'}
        self.batch['requests'].append(record);self.batch['external_requests']+=1
        counts=self.ledger['market_data_api_requests'];counts[kind]=counts.get(kind,0)+1
        self.attempted.add(url);self.save()
        try:
            request=Request(url,headers={'User-Agent':'GrowthObservatory/1.0 public historical research'})
            with urlopen(request,timeout=25) as response:raw=response.read()
            target.parent.mkdir(parents=True,exist_ok=True)
            temp=target.with_suffix('.part');temp.write_bytes(raw);temp.replace(target)
            record.update(status='SUCCESS',sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw),
                          research_path=relative_path,production_admission_approved=False)
            target.with_suffix(target.suffix+'.meta.json').write_text(json.dumps(record,indent=2)+'\n')
            self.save();return raw
        except Exception as error:
            record.update(status='FAILED_NO_RETRY',error=str(error))
            if isinstance(error,HTTPError) and error.code in (402,403,429):self.blocked.add(provider)
            self.batch['blocked_providers']=sorted(self.blocked);self.save();return None

    def finish(self):
        self.batch['status']='COMPLETE'
        self.batch['successes']=sum(r.get('status')=='SUCCESS' for r in self.batch['requests'])
        self.save()
