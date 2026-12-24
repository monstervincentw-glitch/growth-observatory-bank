"""Fetch only the missing pinned session for at most eight reviewed members.

Cache first, no retries or provider switching. Persist before network I/O. This
adds research evidence only; it cannot enroll a stock or backfill an entry signal.
"""
from pathlib import Path
from datetime import date,datetime,timedelta,timezone
from zoneinfo import ZoneInfo
from urllib.parse import quote,urlencode
from urllib.request import Request,urlopen
from urllib.error import HTTPError
import argparse,csv,hashlib,json,math,time

ROOT=Path(__file__).resolve().parent

def sha(raw):return hashlib.sha256(raw).hexdigest()
def finite(x):return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)

def validate_delta(data,symbol,day):
    chart=data['chart']
    if chart.get('error') or len(chart.get('result') or [])!=1:
        raise ValueError('Provider returned no unique chart')
    result=chart['result'][0]
    if result['meta']['symbol']!=symbol or result['meta'].get('currency')!='USD':
        raise ValueError('Symbol or quote currency mismatch')
    stamps=result.get('timestamp') or []
    if len(stamps)!=1:
        raise ValueError('Expected exactly one daily observation')
    observed=datetime.fromtimestamp(stamps[0],timezone.utc).astimezone(ZoneInfo('America/New_York')).date().isoformat()
    if observed!=day:raise ValueError('Provider returned the wrong session')
    q=result['indicators']['quote'][0]
    values={key:q[key][0] for key in ('open','high','low','close','volume') if len(q.get(key,[]))==1}
    if len(values)!=5 or not all(finite(x) for x in values.values()):
        raise ValueError('Missing or misaligned OHLCV')
    if (values['low']<=0 or values['volume']<=0 or
        not values['low']<=min(values['open'],values['close'])<=max(values['open'],values['close'])<=values['high']):
        raise ValueError('Invalid OHLCV bounds')
    return {'price_date':day,'currency':'USD',**values,
            'quote_scope':'RESEARCH_QUOTE_NOT_FORMAL_ADMISSION'}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('inputs',type=Path)
    parser.add_argument('--max-requests',type=int,default=8);args=parser.parse_args()
    if not 1<=args.max_requests<=8:raise SystemExit('Hard limit: eight quote requests')
    inputs=args.inputs.resolve();out=ROOT/'results'
    audit_path=out/'QQQ_101_Latest_Data_Audit_20261224.csv'
    with audit_path.open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
    days={r['檢查收盤'] for r in rows}
    if len(days)!=1:raise ValueError('Mixed close dates in audit')
    day=days.pop()
    holdings_path=ROOT.parents[1]/'docs/qqq-holdings-20261222.json'
    current={h['ticker']:h for h in json.loads(holdings_path.read_bytes())['holdings']
             if h['securityTypeCode'] in ('COM','ADR','DRNY')}
    if len(rows)!=101 or {r['代號'] for r in rows}!=set(current):raise ValueError('Roster mismatch')
    missing=[r for r in rows if r['指定收盤行情已有保存來源']=='否']
    if len(missing)>8:raise ValueError('Audit exceeds reviewed eight-symbol batch')
    plan={'phase':'05_MISSING_CLOSE_QUOTES_ONLY','session':day,'hard_request_limit':args.max_requests,
          'audit_sha256':sha(audit_path.read_bytes()),'holdings_sha256':sha(holdings_path.read_bytes()),
          'members':[{'symbol':r['代號'],'cik':int(r['SEC身分CIK']),
                      'cusip':current[r['代號']]['cusip'],'previous_cached_close':r['研究行情快取最新日']}
                     for r in missing],'production_admission_approved':False}
    ledger_path=out/'request-ledger.json';ledger=json.loads(ledger_path.read_bytes())
    prior=ledger.setdefault('acquisition_batches',[])
    attempted={r['url'] for b in prior for r in b.get('requests',[])}
    blocked={p for b in prior for p in b.get('blocked_providers',[])}
    batch={'phase':'05_MISSING_CLOSE_QUOTES_ONLY','session':day,'status':'RUNNING',
           'request_budget':args.max_requests,'external_requests':0,'requests':[],
           'cache_reused':[],'deferred':[],'plan_sha256':sha(json.dumps(plan,sort_keys=True).encode())}
    prior.append(batch)
    cache=inputs/'public-missing-prices/quote-deltas'/day;cache.mkdir(parents=True,exist_ok=True)
    (out/'acquisition-plan-phase-05.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2)+'\n')
    def checkpoint():
        tmp=ledger_path.with_suffix('.tmp');tmp.write_text(json.dumps(ledger,ensure_ascii=False,indent=2)+'\n');tmp.replace(ledger_path)
        (out/'acquisition-phase-05.json').write_text(json.dumps(batch,ensure_ascii=False,indent=2)+'\n')
    checkpoint()
    start=datetime.combine(date.fromisoformat(day),datetime.min.time(),timezone.utc)
    end=start+timedelta(days=1)
    query=urlencode({'period1':int(start.timestamp()),'period2':int(end.timestamp()),
                     'interval':'1d','events':'div,splits','includePrePost':'false'})
    for member in plan['members']:
        symbol=member['symbol'];target=cache/(symbol+'_chart.json')
        url='https://query1.finance.yahoo.com/v8/finance/chart/'+quote(symbol)+'?'+query
        if target.exists():
            raw=target.read_bytes();details=validate_delta(json.loads(raw),symbol,day)
            batch['cache_reused'].append({'symbol':symbol,'sha256':sha(raw),'path':target.relative_to(inputs).as_posix(),**details})
            checkpoint();continue
        reason=('PROVIDER_STOPPED' if 'Yahoo' in blocked else
                'PREVIOUS_ATTEMPT_NO_RETRY' if url in attempted else
                'REQUEST_BUDGET' if batch['external_requests']>=args.max_requests else None)
        if reason:
            batch['deferred'].append({'symbol':symbol,'reason':reason});checkpoint();continue
        item={'symbol':symbol,'provider':'Yahoo','kind':'price','url':url,'attempts':1,
              'status':'STARTED_NO_AUTOMATIC_RETRY'}
        batch['requests'].append(item);batch['external_requests']+=1
        ledger['market_data_api_requests']['price']+=1;checkpoint()
        try:
            with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=20) as response:raw=response.read()
            # Preserve a rejected response for diagnosis without making it an
            # accepted *_chart.json file in the history inventory.
            try:details=validate_delta(json.loads(raw),symbol,day)
            except Exception:
                rejected=target.with_suffix('.rejected.json');rejected.write_bytes(raw)
                item.update(rejected_response_path=rejected.relative_to(inputs).as_posix(),rejected_sha256=sha(raw))
                raise
            tmp=target.with_suffix('.part');tmp.write_bytes(raw);tmp.replace(target)
            item.update(status='SUCCESS',sha256=sha(raw),bytes=len(raw),**details,
                        research_path=target.relative_to(inputs).as_posix(),
                        production_admission_approved=False)
            # SUCCESS is the request outcome; the separate field retains scope.
            item['status']='SUCCESS'
            target.with_suffix('.json.meta.json').write_text(json.dumps(item,indent=2)+'\n')
        except Exception as error:
            item.update(status='FAILED_NO_RETRY',error=str(error))
            if isinstance(error,HTTPError) and error.code in (402,403,429):blocked.add('Yahoo')
        batch['blocked_providers']=sorted(blocked);checkpoint()
        time.sleep(.25)
    batch.update(status='COMPLETE',successes=sum(r.get('status')=='SUCCESS' for r in batch['requests']))
    checkpoint();print(json.dumps(batch,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
