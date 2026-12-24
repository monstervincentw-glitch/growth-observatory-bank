"""Produce an offline security-identity review queue; never auto-approve aliases."""
from pathlib import Path
import argparse
import json
import pandas as pd

ROOT=Path(__file__).resolve().parent
parser=argparse.ArgumentParser();parser.add_argument('inputs',type=Path)
inputs=parser.parse_args().inputs.resolve();out=ROOT/'results'
intervals=json.loads((out/'candidate-membership-intervals.json').read_text())['intervals']
episodes={}
for interval in intervals:
    for symbol in interval['symbols']:
        rows=episodes.setdefault(symbol,[])
        if rows and rows[-1]['end_exclusive']==interval['start']:
            rows[-1]['end_exclusive']=interval['end_exclusive']
        else:rows.append({'start':interval['start'],'end_exclusive':interval['end_exclusive']})
current_holdings=json.loads((ROOT.parents[1]/'docs/qqq-holdings-20261222.json').read_text())
current={r['ticker']:r for r in current_holdings['holdings'] if r['securityTypeCode'] in ('COM','ADR','DRNY')}
mapping=json.loads((inputs/'public-missing-prices/sec-company-tickers.json').read_text())
cik_by_symbol={r['ticker']:r for r in mapping.values()}
first_trade={}
for path in inputs.rglob('*_chart.json'):
    symbol=path.name.removesuffix('_chart.json')
    try:
        chart=json.loads(path.read_text())['chart']['result'][0]
        timestamp=chart.get('meta',{}).get('firstTradeDate')
        if timestamp:
            day=str(pd.Timestamp(timestamp,unit='s',tz='UTC').date())
            first_trade.setdefault(symbol,set()).add(day)
    except (ValueError,KeyError,TypeError,IndexError):pass
known_ambiguous={'GOOG','GOOGL','ALTR','MNST','SNDK','GEN','LINTA','LBTYA','LBTYK'}
rows=[]
for symbol,history in sorted(episodes.items()):
    dates=first_trade.get(symbol,set())
    flags=[]
    if symbol in known_ambiguous:flags.append('TICKER_REUSE_CLASS_CHANGE_OR_RESTRUCTURING_REVIEW')
    if len(history)>1:flags.append('MULTIPLE_MEMBERSHIP_EPISODES')
    if not cik_by_symbol.get(symbol):flags.append('NO_CURRENT_SEC_TICKER_MAPPING')
    if dates and min(dates)>history[0]['start']:flags.append('VENDOR_FIRST_TRADE_AFTER_FIRST_MEMBERSHIP')
    rows.append({'symbol':symbol,'membership_episodes':len(history),
        'first_membership':history[0]['start'],'last_membership_end_exclusive':history[-1]['end_exclusive'],
        'currently_in_qqq':symbol in current,'current_qqq_cusip':current.get(symbol,{}).get('cusip'),
        'current_sec_cik':cik_by_symbol.get(symbol,{}).get('cik_str'),
        'current_sec_name':cik_by_symbol.get(symbol,{}).get('title'),
        'vendor_first_trade_dates':';'.join(sorted(dates)),
        'flags':';'.join(flags),'historical_security_identity_approved':False})
pd.DataFrame(rows).to_csv(out/'security-identity-review.csv',index=False)
(out/'security-membership-episodes.json').write_text(json.dumps({
    'status':'REVIEW_REQUIRED','current_identifiers_are_not_historical_identity_proof':True,
    'episodes':episodes},indent=2)+'\n')
print('Identity review queue:',len(rows),'symbols;',sum(bool(r['flags']) for r in rows),'with specific flags')
