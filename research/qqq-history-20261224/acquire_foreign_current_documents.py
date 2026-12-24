"""Acquire the reviewed 6-K quarterly reports, sharing the phase13 budget."""
from pathlib import Path
import argparse,json
from bounded_sources import BoundedSources
ROOT=Path(__file__).resolve().parent
PICKS={'NBIS':['nbis-20261112x6k.htm','nbis-20260812x6k.htm','nbis-20251231x20f.htm'],
       'TRI':['q3_2026_interim_report.htm','tri-20260630.htm','q1_2026_interim_report.htm']}
def main():
 p=argparse.ArgumentParser();p.add_argument('inputs',type=Path);a=p.parse_args();session=BoundedSources(a.inputs,'13_FOREIGN_CURRENT_REPORTS',8)
 inventory=json.loads((ROOT/'results/foreign-filing-inventory-phase-13.json').read_bytes());plan=[]
 for m in inventory:
  for doc in PICKS[m['symbol']]:
   matches=[r for r in m['recent_reports'] if r['primaryDocument']==doc];assert len(matches)==1
   report=matches[0];accn=report['accessionNumber'].replace('-','');relative=f"public-missing-prices/sec-filings/{m['cik']}/{accn}/{doc}"
   url=f"https://www.sec.gov/Archives/edgar/data/{m['cik']}/{accn}/{doc}"
   raw=session.fetch(url,relative,'financial');plan.append({**report,'symbol':m['symbol'],'cik':m['cik'],'url':url,'path':relative,'saved':raw is not None})
   (ROOT/'results/foreign-report-plan-phase-13.json').write_text(json.dumps(plan,indent=2)+'\n')
 session.finish();print(json.dumps([{k:r[k] for k in ['symbol','reportDate','primaryDocument','saved']} for r in plan],indent=2))
if __name__=='__main__':main()
