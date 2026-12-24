"""Pin three current-quarter SEC filings; at most eight total requests."""
from pathlib import Path
from datetime import date,timedelta,datetime
from zoneinfo import ZoneInfo
import argparse,csv,json,time
from bounded_sources import BoundedSources

ROOT=Path(__file__).resolve().parent
PHASE='06_CURRENT_SHARE_FILINGS'

def pick_filing(data,cik,period,asof):
    if int(data['cik'])!=cik:raise ValueError('Submission CIK mismatch')
    recent=data['filings']['recent'];keys=['accessionNumber','filingDate','reportDate','form','primaryDocument','acceptanceDateTime']
    if len({len(recent[k]) for k in keys})!=1:raise ValueError('Misaligned submission records')
    cutoff=(date.fromisoformat(asof)-timedelta(days=2)).isoformat()
    close=datetime.fromisoformat(asof+'T16:00:00').replace(tzinfo=ZoneInfo('America/New_York'))
    candidates=[]
    for row in zip(*(recent[k] for k in keys)):
        record=dict(zip(keys,row))
        if record['form'] not in ('10-Q','10-Q/A') or record['reportDate']!=period or record['filingDate']>cutoff:continue
        accepted=datetime.fromisoformat(record['acceptanceDateTime'].replace('Z','+00:00'))
        if accepted.tzinfo is None:raise ValueError('Acceptance timestamp lacks timezone')
        if accepted>close:continue
        document=record['primaryDocument']
        if not document or '..' in document or document.startswith('/') or '://' in document:raise ValueError('Unexpected document path')
        candidates.append(record)
    return max(candidates,key=lambda r:(r['filingDate'],r['acceptanceDateTime'])) if candidates else None

def main():
    parser=argparse.ArgumentParser();parser.add_argument('inputs',type=Path)
    parser.add_argument('--stage',choices=['submissions','documents'],required=True)
    parser.add_argument('--phase',choices=['06','07','08'],default='06')
    parser.add_argument('--symbols',default='DDOG,META,WDAY')
    args=parser.parse_args();out=ROOT/'results'
    with (out/'QQQ_101_Current_Data_View_20261224.csv').open(encoding='utf-8-sig') as f:rows={r['代號']:r for r in csv.DictReader(f)}
    mapping=json.loads((args.inputs/'public-missing-prices/sec-company-tickers.json').read_bytes())
    ciks={r['ticker']:int(r['cik_str']) for r in mapping.values()}
    symbols=args.symbols.split(',')
    if not 1<=len(symbols)<=3 or len(set(symbols))!=len(symbols) or any(s not in rows for s in symbols):
        raise ValueError('Each share-filing phase allows at most three current members')
    session=BoundedSources(args.inputs,args.phase+'_CURRENT_SHARE_FILINGS',8)
    plan_path=out/f'share-filing-plan-phase-{args.phase}.json'
    if args.stage=='submissions':
        plan={'scope':'CURRENT_RESEARCH_ONLY','asof':'2026-12-23','members':[]}
        for symbol in symbols:
            cik=ciks[symbol];period=rows[symbol]['當期選用財報期末']
            relative=f'public-missing-prices/sec-submissions/{symbol}.json'
            raw=session.fetch(f'https://data.sec.gov/submissions/CIK{cik:010d}.json',relative,'identity')
            filing=pick_filing(json.loads(raw),cik,period,plan['asof']) if raw else None
            plan['members'].append({'symbol':symbol,'cik':cik,'period':period,'filing':filing,
                                    'submissions_path':relative,'status':'PINNED' if filing else 'SOURCE_PENDING'})
            plan_path.write_text(json.dumps(plan,indent=2)+'\n');time.sleep(.25)
        print(json.dumps(plan,indent=2))
    else:
        plan=json.loads(plan_path.read_bytes())
        for member in plan['members']:
            f=member['filing']
            if not f:continue
            cik=member['cik'];accn=f['accessionNumber'].replace('-','');document=f['primaryDocument']
            url=f'https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/{document}'
            relative=f'public-missing-prices/sec-filings/{cik}/{accn}/{document}'
            raw=session.fetch(url,relative,'financial')
            member.update(document_url=url,document_path=relative,document_saved=raw is not None)
            plan_path.write_text(json.dumps(plan,indent=2)+'\n');time.sleep(.25)
        session.finish();print(json.dumps(plan,indent=2))

if __name__=='__main__':main()
