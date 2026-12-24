"""Bounded public-source input acquisition; never changes the live website.

Raw vendor charts are candidates until security lineage and adjustments pass.
No absent or failed symbol is removed from the historical universe.
"""
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from urllib.parse import urlencode,quote
import argparse
import hashlib
import json
import time
import pandas as pd

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'results'
parser=argparse.ArgumentParser()
parser.add_argument('inputs',type=Path)
parser.add_argument('--limit',type=int,default=8)
parser.add_argument('--max-requests',type=int,default=17)
args=parser.parse_args()
if not 1<=args.limit<=8:raise SystemExit('Each batch is limited to 8 symbols')
if not 1<=args.max_requests<=17:raise SystemExit('Each batch is limited to 17 requests')
inputs=args.inputs.resolve()
cache=inputs/'public-missing-prices';cache.mkdir(exist_ok=True)
ledger_path=OUT/'request-ledger.json'
ledger=json.loads(ledger_path.read_text())
batch={'status':'RUNNING','limit':args.limit,'requests':[],'external_requests':0}
previous_batches=ledger.get('acquisition_batches',[])
previous_failed_urls={r['url'] for b in previous_batches for r in b.get('requests',[])
                      if r.get('status')!='SUCCESS'}
blocked_providers={provider for b in previous_batches for provider in b.get('blocked_providers',[])}
ledger.setdefault('acquisition_batches',[]).append(batch)
max_requests=min(args.max_requests,2*args.limit+1)
batch['request_budget']=max_requests

def checkpoint():
    ledger_path.write_text(json.dumps(ledger,ensure_ascii=False,indent=2)+'\n')

def fetch(url,target,provider,kind,symbol=None):
    if target.exists():return json.loads(target.read_text())
    if provider in blocked_providers:return None
    if url in previous_failed_urls:return None
    if batch['external_requests']>=max_requests:
        batch['deferred_for_request_budget']=True
        checkpoint()
        return None
    item={'provider':provider,'kind':kind,'symbol':symbol,'url':url,'attempts':1}
    batch['requests'].append(item);batch['external_requests']+=1
    counter=ledger['market_data_api_requests']
    counter[kind]=counter.get(kind,0)+1
    checkpoint()
    try:
        user_agent='GrowthObservatory/1.0 public historical research' if provider=='SEC' else 'Mozilla/5.0'
        with urlopen(Request(url,headers={'User-Agent':user_agent}),timeout=20) as response:
            raw=response.read()
        data=json.loads(raw)
        if kind=='price':
            chart=data['chart']['result'][0]
            if chart['meta']['symbol']!=symbol or not chart['timestamp']:
                raise ValueError('Unexpected chart identity or empty timestamps')
        if kind=='financial' and 'facts' not in data:raise ValueError('Missing company facts')
        temp=target.with_suffix('.part');temp.write_bytes(raw);temp.replace(target)
        item.update(status='SUCCESS',sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw),
                    lineage_status='RAW_CURRENT_ISSUER_NOT_VERIFIED_HISTORICAL_SECURITY')
        target.with_suffix(target.suffix+'.meta.json').write_text(json.dumps(item,indent=2)+'\n')
        checkpoint()
        return data
    except Exception as error:
        item.update(status='FAILED_NO_RETRY',error=str(error))
        if isinstance(error,HTTPError) and error.code in (402,403,429):
            blocked_providers.add(provider)
            item['provider_stopped_for_this_batch']=True
        checkpoint()
        return None

holdings=json.loads((ROOT.parents[1]/'docs/qqq-holdings-20261222.json').read_text())
current={h['ticker']:h for h in holdings['holdings'] if h['securityTypeCode'] in ('COM','ADR','DRNY')}
coverage=pd.read_csv(OUT/'symbol-input-coverage.csv')
# Known class changes and recycled symbols require a separate lineage review.
ambiguous={'GOOG','GOOGL','ALTR','MNST','SNDK','GEN','LINTA','LBTYA','LBTYK'}
missing=coverage[coverage.symbol.isin(current)&~coverage.symbol.isin(ambiguous)].copy()
missing=missing.sort_values(['member_sessions','symbol'],ascending=[False,True])
company_map=fetch('https://www.sec.gov/files/company_tickers.json',cache/'sec-company-tickers.json','SEC','identity')
by_ticker={r['ticker']:r for r in company_map.values()} if company_map else {}
existing_fact_symbols={p.name.removesuffix('_facts.json') for p in inputs.rglob('*_facts.json')}
symbols=[]
for row in missing.itertuples():
    chart_url='https://query1.finance.yahoo.com/v8/finance/chart/'+quote(row.symbol)+'?'+urlencode(
        {'period1':1041379200,'period2':1798070400,'interval':'1d','events':'div,splits'})
    need_price=(not row.price_file_exists and not (cache/f'{row.symbol}_chart.json').exists()
                and chart_url not in previous_failed_urls and 'Yahoo' not in blocked_providers)
    cik=by_ticker.get(row.symbol,{}).get('cik_str')
    fact_url=f'https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json' if cik else None
    need_facts=(row.symbol not in existing_fact_symbols and cik is not None
                and fact_url not in previous_failed_urls and 'SEC' not in blocked_providers)
    if need_price or need_facts:symbols.append(row.symbol)
    if len(symbols)>=args.limit:break
batch['symbols']=symbols
checkpoint()
for symbol in symbols:
    query=urlencode({'period1':1041379200,'period2':1798070400,'interval':'1d','events':'div,splits'})
    row=coverage[coverage.symbol.eq(symbol)].iloc[0]
    if not row.price_file_exists:
        fetch('https://query1.finance.yahoo.com/v8/finance/chart/'+quote(symbol)+'?'+query,
              cache/f'{symbol}_chart.json','Yahoo','price',symbol)
    if symbol not in existing_fact_symbols and symbol in by_ticker and 'SEC' not in blocked_providers:
        cik=int(by_ticker[symbol]['cik_str'])
        facts=fetch(f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json',
                    cache/f'{symbol}_facts.json','SEC','financial',symbol)
        if facts and int(facts.get('cik',-1))!=cik:raise RuntimeError('CIK identity mismatch')
    time.sleep(.35)
batch['status']='COMPLETE'
batch['blocked_providers']=sorted(blocked_providers)
batch['successes']=sum(r.get('status')=='SUCCESS' for r in batch['requests'])
checkpoint()
print(json.dumps(batch,ensure_ascii=False,indent=2),flush=True)
