"""Acquire only two missing quarterly reports per issuer, eight requests max."""
from pathlib import Path
from datetime import date,timedelta,datetime
from zoneinfo import ZoneInfo
import argparse,json,time
from bounded_sources import BoundedSources

ROOT=Path(__file__).resolve().parent

def main():
    parser=argparse.ArgumentParser();parser.add_argument('inputs',type=Path)
    parser.add_argument('--phase',required=True);parser.add_argument('--symbols',required=True)
    parser.add_argument('--quarters',type=int,default=2);parser.add_argument('--annual',action='store_true')
    args=parser.parse_args();symbols=args.symbols.split(',')
    if len(symbols)>3 or not 1<=args.quarters<=2:raise ValueError('Bounded issuer/report count exceeded')
    mapping=json.loads((args.inputs/'public-missing-prices/sec-company-tickers.json').read_bytes())
    ciks={r['ticker']:int(r['cik_str']) for r in mapping.values()}
    session=BoundedSources(args.inputs,args.phase+'_CURRENT_REPORTS',8);asof='2026-12-23'
    cutoff=(date.fromisoformat(asof)-timedelta(days=2)).isoformat()
    path=ROOT/f'results/report-plan-phase-{args.phase}.json'
    plans=json.loads(path.read_bytes())['members'] if path.exists() else []
    def save():path.write_text(json.dumps({'asof':asof,'members':plans},indent=2)+'\n')
    for symbol in symbols:
        plans[:]=[m for m in plans if m['symbol']!=symbol]
        cik=ciks[symbol];meta=f'public-missing-prices/sec-submissions/{symbol}.json'
        raw=session.fetch(f'https://data.sec.gov/submissions/CIK{cik:010d}.json',meta,'identity')
        member={'symbol':symbol,'cik':cik,'reports':[]};plans.append(member);save()
        if not raw:continue
        data=json.loads(raw)
        if int(data['cik'])!=cik:raise ValueError('Submissions issuer mismatch')
        keys=['accessionNumber','filingDate','reportDate','form','primaryDocument','acceptanceDateTime']
        recent=data['filings']['recent'];rows=[dict(zip(keys,r)) for r in zip(*(recent[k] for k in keys))]
        eligible=[r for r in rows if r['filingDate']<=cutoff and r['reportDate'] and r['reportDate']<=asof]
        quarters=sorted({r['reportDate'] for r in eligible if r['form']=='10-Q'},reverse=True)[:args.quarters]
        wanted=[max([r for r in eligible if r['form']=='10-Q' and r['reportDate']==p],key=lambda r:r['filingDate']) for p in quarters]
        if args.annual:
            annual=[r for r in eligible if r['form']=='10-K']
            if annual:wanted.append(max(annual,key=lambda r:r['filingDate']))
        for report in wanted:
            accepted=datetime.fromisoformat(report['acceptanceDateTime'].replace('Z','+00:00'))
            if accepted>datetime.fromisoformat(asof+'T16:00:00').replace(tzinfo=ZoneInfo('America/New_York')):raise ValueError('Unavailable report')
            doc=report['primaryDocument']
            if '..' in doc or doc.startswith('/') or '://' in doc:raise ValueError('Invalid document path')
            accn=report['accessionNumber'].replace('-','');url=f'https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/{doc}'
            relative=f'public-missing-prices/sec-filings/{cik}/{accn}/{doc}'
            body=session.fetch(url,relative,'financial')
            member['reports'].append({**report,'url':url,'path':relative,'saved':body is not None});save();time.sleep(.25)
    session.finish();print(json.dumps({'asof':asof,'members':plans},indent=2))

if __name__=='__main__':main()
