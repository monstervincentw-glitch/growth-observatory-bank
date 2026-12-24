"""Two-request cap: independently check a stale retained ETSY quote's session."""
from pathlib import Path
from datetime import datetime,timezone
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from urllib.parse import urlencode
import argparse,json,hashlib
ROOT=Path(__file__).resolve().parent

def main():
 p=argparse.ArgumentParser();p.add_argument('inputs',type=Path);a=p.parse_args();out=ROOT/'results'
 ledger_path=out/'request-ledger.json';ledger=json.loads(ledger_path.read_bytes());phase='12_RETAINED_QUOTE_DATE_DIAGNOSIS'
 batches=ledger['acquisition_batches'];batch=next((b for b in batches if b.get('phase')==phase),None)
 if batch is None:
  batch={'phase':phase,'request_budget':2,'external_requests':0,'requests':[],'cache_reused':[],'deferred':[],'status':'RUNNING'};batches.append(batch)
 cache=a.inputs/'public-missing-prices/quote-corroboration/2026-12-23';cache.mkdir(parents=True,exist_ok=True)
 def checkpoint():
  temp=ledger_path.with_suffix('.tmp');temp.write_text(json.dumps(ledger,ensure_ascii=False,indent=2)+'\n');temp.replace(ledger_path)
  (out/'acquisition-phase-12.json').write_text(json.dumps(batch,indent=2)+'\n')
 start=int(datetime(2026,12,23,tzinfo=timezone.utc).timestamp());end=start+86400
 sources=[('Yahoo','ETSY_yahoo.json','https://query1.finance.yahoo.com/v8/finance/chart/ETSY?'+urlencode({'period1':start,'period2':end,'interval':'1d','events':'div,splits','includePrePost':'false'})),('FinMind','ETSY_finmind.json','https://api.finmindtrade.com/api/v4/data?'+urlencode({'dataset':'USStockPrice','data_id':'ETSY','start_date':'2026-12-22','end_date':'2026-12-23'}))]
 for provider,name,url in sources:
  target=cache/name
  if target.exists():
   meta=json.loads(Path(str(target)+'.meta.json').read_bytes());assert hashlib.sha256(target.read_bytes()).hexdigest()==meta['sha256'];continue
  attempted={r['url'] for b in batches for r in b.get('requests',[])}
  if url in attempted or batch['external_requests']>=2:continue
  if any(provider in b.get('blocked_providers',[]) for b in batches):continue
  item={'provider':provider,'kind':'price','symbol':'ETSY','url':url,'attempts':1,'status':'STARTED_NO_AUTOMATIC_RETRY'}
  batch['requests'].append(item);batch['external_requests']+=1;ledger['market_data_api_requests']['price']+=1;checkpoint()
  try:
   with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=30) as response:raw=response.read()
   target.write_bytes(raw);obj=json.loads(raw)
   if provider=='Yahoo':
    from acquire_quote_deltas import validate_delta
    item['quote']=validate_delta(obj,'ETSY','2026-12-23')
   else:
    if obj.get('status') in (402,403,429):batch.setdefault('blocked_providers',[]).append(provider)
    if obj.get('status')!=200 or not isinstance(obj.get('data'),list):raise ValueError('FinMind source did not return accepted rows')
    rows=obj['data'];assert rows and all(r['stock_id']=='ETSY' and '2026-12-22'<=r['date']<='2026-12-23' for r in rows)
    item['dates']=[r['date'] for r in rows]
   item.update(status='SUCCESS',sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw),research_path=target.relative_to(a.inputs).as_posix(),production_admission_approved=False)
  except Exception as e:
   item.update(status='FAILED_NO_RETRY',error=str(e))
   if isinstance(e,HTTPError) and e.code in (402,403,429):batch.setdefault('blocked_providers',[]).append(provider)
  Path(str(target)+'.meta.json').write_text(json.dumps(item,indent=2)+'\n');checkpoint()
 batch.update(status='COMPLETE',successes=sum(r['status']=='SUCCESS' for r in batch['requests']));checkpoint();print(json.dumps(batch,indent=2))
if __name__=='__main__':main()
