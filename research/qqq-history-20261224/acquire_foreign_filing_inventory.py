"""Review foreign-issuer filing inventory before acquiring exact report exhibits."""
from pathlib import Path
import argparse,json
from bounded_sources import BoundedSources
ROOT=Path(__file__).resolve().parent

def main():
 p=argparse.ArgumentParser();p.add_argument('inputs',type=Path);a=p.parse_args()
 session=BoundedSources(a.inputs,'13_FOREIGN_CURRENT_REPORTS',8);out=[]
 for symbol,cik in [('NBIS',1513845),('TRI',1075124)]:
  raw=session.fetch(f'https://data.sec.gov/submissions/CIK{cik:010d}.json',f'public-missing-prices/sec-submissions/{symbol}.json','identity')
  if raw is None:continue
  d=json.loads(raw);assert int(d['cik'])==cik and symbol in d['tickers']
  keys=['accessionNumber','filingDate','reportDate','form','primaryDocument','primaryDocDescription','acceptanceDateTime'];recent=d['filings']['recent']
  records=[dict(zip(keys,r)) for r in zip(*(recent[k] for k in keys))]
  reports=[r for r in records if r['form'] in ('6-K','20-F') and '2026-01-01'<=r['filingDate']<='2026-12-21']
  out.append({'symbol':symbol,'cik':cik,'recent_reports':reports[:24]})
 (ROOT/'results/foreign-filing-inventory-phase-13.json').write_text(json.dumps(out,indent=2)+'\n');session.finish()
 print(json.dumps(out,indent=2))
if __name__=='__main__':main()
