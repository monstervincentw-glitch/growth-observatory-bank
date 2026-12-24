"""Fetch class-rights annual reports from already cached SEC submissions."""
from pathlib import Path
from datetime import date,timedelta,datetime
from zoneinfo import ZoneInfo
import argparse,json,time
from bounded_sources import BoundedSources

ROOT=Path(__file__).resolve().parent

def main():
    parser=argparse.ArgumentParser();parser.add_argument('inputs',type=Path)
    parser.add_argument('--phase',required=True);parser.add_argument('--symbols',required=True)
    args=parser.parse_args();symbols=args.symbols.split(',')
    if len(symbols)>2:raise ValueError('At most two rights documents in remaining phase slots')
    session=BoundedSources(args.inputs,args.phase+'_CURRENT_SHARE_FILINGS',8)
    asof='2026-12-23';cutoff=(date.fromisoformat(asof)-timedelta(days=2)).isoformat()
    result=[]
    for symbol in symbols:
        data=json.loads((args.inputs/f'public-missing-prices/sec-submissions/{symbol}.json').read_bytes())
        recent=data['filings']['recent'];keys=['accessionNumber','filingDate','reportDate','form','primaryDocument','acceptanceDateTime']
        candidates=[dict(zip(keys,r)) for r in zip(*(recent[k] for k in keys))
                    if dict(zip(keys,r))['form']=='10-K' and dict(zip(keys,r))['filingDate']<=cutoff]
        if not candidates:result.append({'symbol':symbol,'status':'ANNUAL_NOT_IN_CACHED_RECENT_SUBMISSIONS'});continue
        filing=max(candidates,key=lambda r:(r['filingDate'],r['acceptanceDateTime']))
        accepted=datetime.fromisoformat(filing['acceptanceDateTime'].replace('Z','+00:00'))
        if accepted>datetime.fromisoformat(asof+'T16:00:00').replace(tzinfo=ZoneInfo('America/New_York')):raise ValueError('Future annual filing')
        document=filing['primaryDocument']
        if '..' in document or document.startswith('/') or '://' in document:raise ValueError('Invalid document path')
        cik=int(data['cik']);accn=filing['accessionNumber'].replace('-','')
        url=f'https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/{document}'
        relative=f'public-missing-prices/sec-filings/{cik}/{accn}/{document}'
        raw=session.fetch(url,relative,'financial')
        result.append({'symbol':symbol,'cik':cik,'filing':filing,'url':url,'path':relative,'saved':raw is not None})
        time.sleep(.25)
    session.finish();(ROOT/f'results/equity-terms-phase-{args.phase}.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))

if __name__=='__main__':main()
