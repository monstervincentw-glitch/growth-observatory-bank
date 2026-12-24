"""Verify issuer scope, source precision and signed operating-result bridges."""
import copy,unittest
from inline_statement_rows import extract_rows,merge_canonical,alias_utility_revenue
from inline_share_evidence import extract_cover_shares,extract_consolidated_common
from test_primary_financial_repairs import document
from repair_operating_results import PBT,operating_rows,current_ttm
REPORT={'reportDate':'2026-09-30','filingDate':'2026-11-04','accessionNumber':'a','form':'10-Q'}

def monetary(values,cik=123,dimension='',end='2026-09-30',unit='USD'):
    return ('<html><ix:nonnumeric name="dei:DocumentPeriodEndDate">2026-09-30</ix:nonnumeric>'
      f'<xbrli:unit id="u"><xbrli:measure>iso4217:{unit}</xbrli:measure></xbrli:unit>'
      f'<xbrli:context id="c"><xbrli:entity><xbrli:identifier>{cik}</xbrli:identifier>{dimension}</xbrli:entity>'
      f'<xbrli:period><xbrli:startdate>2026-01-01</xbrli:startdate><xbrli:enddate>{end}</xbrli:enddate></xbrli:period></xbrli:context>'+
      ''.join(f'<ix:nonfraction name="us-gaap:Revenues" contextref="c" unitref="u" scale="{scale}" decimals="{decimals}">{value}</ix:nonfraction>' for value,scale,decimals in values)+'</html>').encode()

class InlineTests(unittest.TestCase):
    def test_precision_selects_exact_over_rounded(self):
        rows=extract_rows(monetary([(100,6,-6),(100400000,0,0)]),123,REPORT,'2026-12-23')
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['val'],100400000)
    def test_real_conflict_blocks(self):
        with self.assertRaises(ValueError):extract_rows(monetary([(100,6,-6),(102000000,0,0)]),123,REPORT,'2026-12-23')
    def test_subsidiary_segment_future_and_wrong_currency_excluded(self):
        cases=[{'cik':999},{'dimension':'<xbrli:segment><xbrldi:explicitmember dimension="g:Axis">g:Member</xbrldi:explicitmember></xbrli:segment>'},{'end':'2026-12-31'},{'unit':'EUR'}]
        for kw in cases:self.assertEqual(extract_rows(monetary([(100,0,0)],**kw),123,REPORT,'2026-12-23'),[])
    def test_unavailable_document_rejected(self):
        with self.assertRaises(ValueError):extract_rows(monetary([(100,0,0)]),123,{**REPORT,'filingDate':'2026-12-22'},'2026-12-23')
    def test_canonical_merge_preserves_input_and_rejects_conflicts(self):
        rows=extract_rows(monetary([(100,0,0)]),123,REPORT,'2026-12-23');p={'facts':{}};before=copy.deepcopy(p)
        merged,evidence=merge_canonical(p,rows);self.assertEqual(p,before);self.assertEqual(len(evidence),1)
        rows[0]['val']=102
        with self.assertRaises(ValueError):merge_canonical(merged,rows)
    def test_alias_never_overwrites_conflicting_total(self):
        r={'start':'2026-01-01','end':'2026-09-30','accn':'a','filed':'2026-11-04','val':100}
        p={'facts':{'us-gaap':{'RegulatedAndUnregulatedOperatingRevenue':{'units':{'USD':[r]}},'Revenues':{'units':{'USD':[{**r,'val':99}]}}}}}
        with self.assertRaises(ValueError):alias_utility_revenue(p,'2026-12-23')

class ExtraShareTests(unittest.TestCase):
    def test_fixed_zero_class_kept(self):
        raw=document((('A',100,'0','0','2026-10-28'),('B',20,'0','0','2026-10-28'),('C','no','0','0','2026-10-28'))).replace(b'>no</ix:nonfraction>',b' format="ixt:fixed-zero">no</ix:nonfraction>')
        # Add the transformation to the opening tag, preserving valid markup.
        raw=raw.replace(b'decimals="0" format',b'decimals="0" format')
        self.assertEqual(extract_cover_shares(raw,123,'TEST','2026-09-30','2026-11-04','2026-12-23',['A','B','C'])['shares'],120)
    def test_consolidated_aggregate_is_bound_to_document_identity(self):
        extra='<xbrli:context id="agg"><xbrli:entity><xbrli:identifier>123</xbrli:identifier><xbrli:segment><xbrldi:explicitmember dimension="g:StatementEquityComponentsAxis">g:CommonStockMember</xbrldi:explicitmember></xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2026-09-30</xbrli:instant></xbrli:period></xbrli:context><ix:nonfraction name="us-gaap:CommonStockSharesOutstanding" contextref="agg" unitref="shares" scale="6" decimals="-6">589</ix:nonfraction>'
        raw=document(extra=extra)
        result=extract_consolidated_common(raw,123,'TEST','2026-09-30','2026-11-04','2026-12-23')
        self.assertEqual(result['shares'],589000000);self.assertTrue(result['rounded'])
        with self.assertRaises(ValueError):extract_consolidated_common(raw.replace(b'>TEST<',b'>WRONG<'),123,'TEST','2026-09-30','2026-11-04','2026-12-23')
    def test_founder_is_preserved_for_explicit_rights_review(self):
        raw=document((('A',100,'0','0','2026-10-28'),('B',20,'0','0','2026-10-28'),('C',1,'0','0','2026-10-28'))).replace(b'CommonClassCMember',b'FounderShareMember')
        r=extract_cover_shares(raw,123,'TEST','2026-09-30','2026-11-04','2026-12-23',['A','B','FOUNDER'])
        self.assertEqual(r['shares'],121);self.assertIn('FOUNDER',[x['class'] for x in r['classes']])

def facts(values,start='2026-01-01',end='2026-09-30'):
    return [{'tag':tag,'val':value,'unit':'USD','start':start,'end':end,'accn':'a','filed':'2026-11-04','form':'10-Q','precision':0} for tag,value in values.items()]

class OperatingTests(unittest.TestCase):
    def test_bkr_signed_nonoperating_losses_added_back(self):
        rows=facts({PBT:519,'OtherNonoperatingIncomeExpense':-157,'InterestIncomeExpenseNet':-177})
        self.assertEqual(operating_rows(rows,'BKR')[0]['val'],853)
    def test_pcar_financial_services_interest_not_added_back(self):
        rows=facts({PBT:3023.5,'InvestmentIncomeNet':346.1,'OtherNonoperatingIncomeExpense':-284.3,'InterestExpense':999})
        self.assertAlmostEqual(operating_rows(rows,'PCAR')[0]['val'],2961.7)
    def test_kla_pretax_bridge_requires_explicit_reconciliation(self):
        values={'RevenueFromContractWithCustomerExcludingAssessedTax':100,'CostOfRevenue':30,'ResearchAndDevelopmentExpense':10,'SellingGeneralAndAdministrativeExpense':10,PBT:48,'InterestExpenseNonoperating':5,'OtherNonoperatingIncomeExpense':3}
        self.assertEqual(operating_rows(facts(values),'KLAC')[0]['val'],50)
        values[PBT]=55
        with self.assertRaises(ValueError):operating_rows(facts(values),'KLAC')
    def test_exact_ttm_and_missing_comparative_blocks(self):
        r=lambda start,end,val,filed:{'start':start,'end':end,'val':val,'filed':filed}
        rows=[r('2025-01-01','2025-12-31',100,'2026-02-01'),r('2026-01-01','2026-09-30',90,'2026-11-04'),r('2025-01-01','2025-09-30',60,'2026-11-04')]
        self.assertEqual(current_ttm(rows,'2026-09-30')['value'],130)
        self.assertEqual(current_ttm(rows,'2026-09-30')['max_filed'],'2026-11-04')
        rows[-1]['start']='2025-02-01'
        with self.assertRaises(ValueError):current_ttm(rows,'2026-09-30')

if __name__=='__main__':unittest.main()
