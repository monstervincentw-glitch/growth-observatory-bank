"""Persist all saved current-close values with provenance; no historical fill."""
from pathlib import Path
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
import argparse,csv,hashlib,json,sys
from audit_current_financials import finite,formal_quote_available

ROOT=Path(__file__).resolve().parent

def main():
    parser=argparse.ArgumentParser();parser.add_argument('inputs',type=Path);parser.add_argument('release',type=Path)
    args=parser.parse_args()
    def offline(event,args):
        if event=='socket.connect':raise RuntimeError('Saved quote view forbids network access')
    sys.addaudithook(offline)
    release_bytes=args.release.read_bytes();release=json.loads(release_bytes)
    block=release['snapshot']['markets']['US'];asof=block['macro']['marketAsOf']
    symbols=set(block['macro']['researchPool']['latestQQQSymbols'])
    stocks={s['symbol']:s for s in block['stocks']}
    with (ROOT/'results/price-source-inventory.csv').open() as f:inventory=list(csv.DictReader(f))
    choices={}
    for symbol in symbols:
        stock=stocks.get(symbol)
        if formal_quote_available(stock,asof):
            choices[symbol]={'symbol':symbol,'date':asof,'currency':stock['currency'],'close':stock['close'],
                             'source_kind':'SAVED_FORMAL_SNAPSHOT','source_sha256':hashlib.sha256(release_bytes).hexdigest(),
                             'source_validation':stock['priceValidation'],'history_fill_approved':False,
                             'new_admission_approved':False}
    for record in inventory:
        symbol=record['symbol']
        if symbol not in symbols or symbol in choices and choices[symbol]['source_kind']=='SAVED_FORMAL_SNAPSHOT':continue
        source=args.inputs/record['path'];raw=source.read_bytes();chart=json.loads(raw)['chart']['result'][0]
        if chart['meta']['symbol']!=symbol or chart['meta'].get('currency')!='USD':continue
        quote=chart['indicators']['quote'][0]
        for i,t in enumerate(chart['timestamp']):
            day=datetime.fromtimestamp(t,timezone.utc).astimezone(ZoneInfo('America/New_York')).date().isoformat()
            value=quote['close'][i]
            if day!=asof or not finite(value) or value<=0:continue
            if symbol in choices and abs(choices[symbol]['close']-value)>1e-8:
                raise ValueError('Conflicting saved same-session closes: '+symbol)
            choices[symbol]={'symbol':symbol,'date':asof,'currency':'USD','close':value,
                             'source_kind':'SAVED_SINGLE_VENDOR_RESEARCH_QUOTE','source_path':record['path'],
                             'source_sha256':hashlib.sha256(raw).hexdigest(),
                             'source_validation':'RESEARCH_ONLY_NOT_FORMAL_CROSS_SOURCE_VALIDATION',
                             'history_fill_approved':False,'new_admission_approved':False}
    result={'as_of_close':asof,'qqq_lines':len(symbols),'saved_quotes':len(choices),
            'missing':sorted(symbols-set(choices)),'quotes':dict(sorted(choices.items())),
            'provider_requests':0,'production_changed':False}
    (ROOT/'results/saved-close-quotes-phase-05.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='quotes'},indent=2))

if __name__=='__main__':main()
