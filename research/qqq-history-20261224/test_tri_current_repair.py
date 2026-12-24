import unittest,pandas as pd
from repair_tri_current import parse_current
DATES=['September 30, 2026','June 30, 2026','March 31, 2026','December 31, 2025','September 30, 2025','June 30, 2025','March 31, 2025','December 31, 2024']
REVENUE=[1833,1843,1975,1873,1658,1671,1784,1765]
OP=[402,498,571,453,517,365,488,625]
def statement_row(name,values):
 r=[name]+[None]*10
 for i,v in zip([4,6,8,10],values):r[i]=v
 return r
def fixture():
 q=pd.DataFrame([['']+['Quarters ended']*8,['(millions of U.S. dollars, except per share amounts)']+DATES,['Revenues']+REVENUE,['Operating profit']+OP])
 cash=pd.DataFrame([['']+['Three months ended September 30']*2+['Nine months ended September 30']*2+['Year ended December 31']*2,
 ['(millions of U.S. dollars)',2026,2025,2026,2025,'2025 - Reported','2025 - Revised'],['Net cash provided by operating activities(1)',599,704,2024,1895,2651,2651]])
 income=pd.DataFrame([['CONTINUING OPERATIONS']+[None]*10,statement_row('Revenues',[1833,1658,5651,5113]),statement_row('Operating profit',[402,517,1471,1370])])
 cf=pd.DataFrame([['OPERATING ACTIVITIES']+[None]*10,statement_row('Net cash provided by operating activities',[599,704,2024,1895])])
 return [q,cash],[income,cf],'Share capitalAs of November 2, 2026, we had outstanding 433,458,865 common shares, 6,000,000 preference shares.'
def parse(mda,statements,text,filed='2026-11-04'):
 return parse_current(mda,statements,text,filed,'2026-12-23')
class TRIReportTests(unittest.TestCase):
 def test_eight_reported_quarters_and_same_filing_cash_flow_bridge(self):
  f,e=parse(*fixture());self.assertEqual(f['revenue_ttm'],7524e6);self.assertEqual(f['operating_income_ttm'],1924e6);self.assertEqual(f['cfo_ttm'],2780e6);self.assertEqual(f['shares'],433458865);self.assertEqual(f['shares_date'],'2026-11-02');self.assertEqual(e['quarter_ends'][-1],'2024-12-31')
 def test_missing_quarter_and_currency_header_cannot_be_inferred(self):
  for value in ['September 30, 2024','']:
   m,s,t=fixture();m[0].iloc[1,8]=value
   with self.assertRaises(ValueError):parse(m,s,t)
  m,s,t=fixture();m[0].iloc[1,0]='millions of euros'
  with self.assertRaises(ValueError):parse(m,s,t)
 def test_statement_crosschecks_block_disagreement(self):
  m,s,t=fixture();s[0].iloc[1,8]=5652
  with self.assertRaises(ValueError):parse(m,s,t)
  m,s,t=fixture();s[1].iloc[1,8]=2025
  with self.assertRaises(ValueError):parse(m,s,t)
 def test_same_filing_revised_annual_cash_flow_has_priority(self):
  m,s,t=fixture();m[1].iloc[2,6]=2700
  self.assertEqual(parse(m,s,t)[0]['cfo_ttm'],2829e6)
 def test_eps_averages_and_unavailable_share_date_rejected(self):
  m,s,t=fixture()
  with self.assertRaises(ValueError):parse(m,s,'Weighted-average number of common shares outstanding 433,458,865')
  with self.assertRaises(ValueError):parse(m,s,t,'2026-11-01')
  with self.assertRaises(ValueError):parse(m,s,t,'2026-12-22')
if __name__=='__main__':unittest.main()
