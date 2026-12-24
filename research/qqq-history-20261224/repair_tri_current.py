"""TRI current-only exact reported quarterly table, cash-flow bridge and shares.

All quarterly values and the revised annual cash flow are explicitly present in
one 6-K's MD&A. Do not fabricate quarters or use EPS weighted-average shares.
"""
from pathlib import Path
from datetime import date,timedelta
from decimal import Decimal
from dateutil.parser import parse as parse_date
from lxml import etree
import argparse,copy,hashlib,io,json,re,sys
import pandas as pd
from audit_current_financials import classify,clean
ROOT=Path(__file__).resolve().parent

def label(x):
 if pd.isna(x):return ''
 return ' '.join(str(x).replace('\u200b','').replace('\xa0',' ').split())
def number(x):
 s=label(x).replace(',','').replace('$','')
 if s in ('-','—','–'):return 0.0
 if s.startswith('(') and s.endswith(')'):s='-'+s[1:-1]
 value=Decimal(s)
 if not value.is_finite():raise ValueError('Nonfinite reported amount')
 return float(value)
def row(table,name):
 matches=[r for r in table.to_numpy().tolist() if label(r[0])==name]
 if len(matches)!=1:raise ValueError('Missing or ambiguous reported line: '+name)
 return matches[0]
def unique(tables,predicate):
 selected=[t for t in tables if predicate(t)]
 if len(selected)!=1:raise ValueError('Missing or ambiguous report table')
 return selected[0]
def contains(t,needle):return any(needle.lower() in label(x).lower() for x in t.to_numpy().ravel())
def exact_four(table,name):
 values=[number(v) for v in row(table,name)[3:] if label(v)]
 if len(values)!=4:raise ValueError('Expected current/prior quarter and YTD columns')
 return values

def parse_current(mda_tables,statement_tables,mda_text,filed,asof):
 if filed>(date.fromisoformat(asof)-timedelta(days=2)).isoformat():raise ValueError('Unavailable source filing')
 quarterly=unique(mda_tables,lambda t:t.shape[1]==9 and contains(t,'Quarters ended') and contains(t,'Revenues') and contains(t,'Operating profit'))
 headers=[r for r in quarterly.to_numpy().tolist() if 'millions of U.S. dollars' in label(r[0])]
 if len(headers)!=1:raise ValueError('Quarterly table lacks explicit USD millions')
 ends=[parse_date(label(v)).date().isoformat() for v in headers[0][1:]]
 if ends!=['2026-09-30','2026-06-30','2026-03-31','2025-12-31','2025-09-30','2025-06-30','2025-03-31','2024-12-31']:
  raise ValueError('Unexpected or noncontiguous eight reported quarters')
 revenue=[number(x)*1e6 for x in row(quarterly,'Revenues')[1:]]
 op=[number(x)*1e6 for x in row(quarterly,'Operating profit')[1:]]
 if not all(v>0 for v in revenue):raise ValueError('Invalid consolidated revenues')
 income=unique(statement_tables,lambda t:t.shape[1]==11 and contains(t,'Revenues') and contains(t,'Operating profit') and contains(t,'CONTINUING OPERATIONS') and not contains(t,'Adjusted EBITDA'))
 for key,values in [('Revenues',revenue),('Operating profit',op)]:
  q,prior,ytd,prior_ytd=exact_four(income,key)
  expected=[values[0],values[4],sum(values[:3]),sum(values[4:7])]
  if any(abs(a*1e6-b)>1 for a,b in zip([q,prior,ytd,prior_ytd],expected)):raise ValueError('Quarterly summary disagrees with consolidated income statement')
 cash=unique(mda_tables,lambda t:t.shape[1]==7 and contains(t,'2025 - Reported') and contains(t,'2025 - Revised') and contains(t,'Net cash provided by operating activities'))
 if not contains(cash,'millions of U.S. dollars') or not contains(cash,'Nine months ended September 30') or not contains(cash,'Year ended December 31'):
  raise ValueError('Cash-flow currency or period header mismatch')
 cash_names=[label(x) for x in cash.iloc[:,0] if label(x).startswith('Net cash provided by operating activities')]
 if len(cash_names)!=1:raise ValueError('Missing or ambiguous total CFO')
 cfo=[number(v)*1e6 for v in row(cash,cash_names[0])[1:]]
 if len(cfo)!=6:raise ValueError('Expected 2026/2025 quarter, YTD, reported and revised annual CFO')
 statement_cash=unique(statement_tables,lambda t:t.shape[1]==11 and contains(t,'OPERATING ACTIVITIES') and any(label(x)=='Net cash provided by operating activities' for x in t.iloc[:,0]))
 actual=[v*1e6 for v in exact_four(statement_cash,'Net cash provided by operating activities')]
 if any(abs(a-b)>1 for a,b in zip(actual,cfo[:4])):raise ValueError('MD&A cash flow disagrees with consolidated statement')
 # The revised FY2025, current YTD2026 and comparative YTD2025 are all
 # explicitly supplied in this same filing and currency.
 cfo_ttm=cfo[5]+cfo[2]-cfo[3]
 match=re.search(r'Share capital\s*As of (November\s+2,\s+2026), we had outstanding ([\d,]+) common shares,',mda_text)
 if not match:raise ValueError('Missing explicit current common shares; EPS averages are not accepted')
 shares_date=parse_date(match.group(1)).date().isoformat();shares=int(match.group(2).replace(',',''))
 if shares<=0 or not ends[0]<=shares_date<=filed:raise ValueError('Invalid current common share disclosure')
 ttm=sum(revenue[:4]);prior=sum(revenue[4:]);qgrowth=revenue[0]/revenue[4]-1
 financial={'financial_status':'ok','financial_currency':'USD','latest_period':ends[0],'financial_age_days':(date.fromisoformat(asof)-date.fromisoformat(ends[0])).days,
  'revenue_ttm':ttm,'revenue_growth':ttm/prior-1,'quarterly_growth':qgrowth,'growth_acceleration':qgrowth-(revenue[1]/revenue[5]-1),
  'operating_income_ttm':sum(op[:4]),'operating_margin':sum(op[:4])/ttm,'cfo_ttm':cfo_ttm,'cfo_margin':cfo_ttm/ttm,
  'shares':shares,'shares_date':shares_date,'shares_filed':filed,'max_input_filed':filed}
 evidence={'quarter_ends':ends,'quarter_revenues_USD':revenue,'quarter_operating_profit_USD':op,'cash_flow_values_USD':cfo,
  'cash_flow_TTM_formula':'revised FY2025 + YTD2026 - YTD2025; all explicitly in the same 6-K',
  'share_basis':'Explicit outstanding common shares; excludes separately disclosed preference shares, options and RSUs; no weighted-average EPS shares',
  'corporate_action_note':'The same report discloses a May2026 capital return/share consolidation; current common share count is dated after it. No historical price or trade reconstruction approved.'}
 return financial,evidence

def main():
 p=argparse.ArgumentParser();p.add_argument('inputs',type=Path);a=p.parse_args();out=ROOT/'results'
 def offline(event,args):
  if event=='socket.connect':raise RuntimeError('TRI repair build forbids network access')
 sys.addaudithook(offline)
 plan=json.loads((out/'foreign-exhibit-plan-phase-14.json').read_bytes());documents=[];tables={};visible='';filed=None
 for kind,needle in [('mda','Discussion'),('statements','Financial Statements')]:
  candidates=[r for r in plan if r['symbol']=='TRI' and r['cik']==1075124 and r['reportDate']=='2026-09-30' and needle in r['exhibit_title'] and r['saved']]
  if len(candidates)!=1:raise ValueError('Exact current 6-K exhibit binding missing')
  r=candidates[0];raw=(a.inputs/r['path']).read_bytes();meta=json.loads(Path(str(a.inputs/r['path'])+'.meta.json').read_bytes())
  if hashlib.sha256(raw).hexdigest()!=meta['sha256'] or meta['url']!=r['url']:raise ValueError('Source evidence changed')
  if filed and filed!=r['filingDate']:raise ValueError('Exhibits are not the same filing release')
  filed=r['filingDate'];tables[kind]=pd.read_html(io.BytesIO(raw),flavor='lxml',displayed_only=False)
  x=etree.HTML(raw);text=' '.join(''.join(x.itertext()).replace('\u200b','').split())
  if 'Thomson Reuters Third Quarter Report 2026' not in text:raise ValueError('Exhibit issuer/report identity mismatch')
  if kind=='mda':visible=text
  documents.append({'url':r['url'],'path':r['path'],'sha256':meta['sha256'],'filed':filed,'accession':r['accessionNumber'],'cover_sha256':r['cover_sha256']})
 financial,evidence=parse_current(tables['mda'],tables['statements'],visible,filed,'2026-12-23')
 prior=json.loads((out/'current-financial-repairs-phase-11.json').read_bytes());prior['phase']='14_TRI_SAME_FILING_QUARTERLY_SUMMARY_REPAIR'
 prior['repairs']['TRI']={'financial':financial,'classification':classify(financial,'2026-12-23',['USD']),'evidence':{**evidence,'documents':documents},'repair_scope':'CURRENT_RESEARCH_ONLY_NO_HISTORICAL_FILL_OR_FORMAL_ENTRY'}
 (out/'current-financial-repairs-phase-14.json').write_text(json.dumps(clean(prior),ensure_ascii=False,indent=2,allow_nan=False)+'\n')
 print(json.dumps({'TRI':financial,'fields_and_age_ok':prior['repairs']['TRI']['classification']['fields_and_age_ok']},indent=2))
if __name__=='__main__':main()
