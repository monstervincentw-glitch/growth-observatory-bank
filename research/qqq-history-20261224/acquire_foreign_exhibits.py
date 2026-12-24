"""Follow reviewed financial-statement links within the exact SEC accession."""
from pathlib import Path
from urllib.parse import urljoin,urlparse
from lxml import etree
import argparse,json,hashlib
from bounded_sources import BoundedSources
ROOT=Path(__file__).resolve().parent

def main():
 p=argparse.ArgumentParser();p.add_argument('inputs',type=Path);a=p.parse_args();session=BoundedSources(a.inputs,'14_FOREIGN_FINANCIAL_EXHIBITS',8)
 reports=json.loads((ROOT/'results/foreign-report-plan-phase-13.json').read_bytes());plan=[]
 for report in reports:
  if not report['saved'] or report['form']!='6-K':continue
  cover=(a.inputs/report['path']).read_bytes();root=etree.HTML(cover)
  links=[(x.get('href'),' '.join(''.join(x.itertext()).split())) for x in root.xpath('//a[@href]')]
  wanted=[(h,t) for h,t in links if 'Consolidated Financial Statements' in t]
  assert len(wanted)==1
  if report['primaryDocument'] in ('nbis-20261112x6k.htm','q3_2026_interim_report.htm'):
   wanted += [(h,t) for h,t in links if 'Operating and Financial Review' in t or "Management's Discussion and Analysis" in t]
  for href,title in wanted:
   url=urljoin(report['url'],href);prefix=report['url'].rsplit('/',1)[0]+'/'
   if not url.startswith(prefix) or urlparse(url).hostname!='www.sec.gov' or '/' in url[len(prefix):]:raise ValueError('Exhibit escaped exact issuer/accession directory')
   path=report['path'].rsplit('/',1)[0]+'/'+url[len(prefix):];body=session.fetch(url,path,'financial')
   plan.append({**report,'cover_path':report['path'],'cover_sha256':hashlib.sha256(cover).hexdigest(),'exhibit_title':title,'url':url,'path':path,'saved':body is not None})
   (ROOT/'results/foreign-exhibit-plan-phase-14.json').write_text(json.dumps(plan,indent=2)+'\n')
 session.finish();print(json.dumps([{k:r[k] for k in ['symbol','exhibit_title','path','saved']} for r in plan],indent=2))
if __name__=='__main__':main()
