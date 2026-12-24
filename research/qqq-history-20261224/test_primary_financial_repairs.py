"""Cover classes, scale, timing and same-filing CFO reconciliation tests."""
import copy,unittest
from inline_share_evidence import extract_cover_shares
from current_financial_repairs import reconcile_total_cfo

def document(classes=(('A',100,'0','0','2026-10-28'),('B',20,'0','0','2026-10-28')),cik=123,period='2026-09-30',extra=''):
    body=['<html><body><ix:nonnumeric name="dei:DocumentType">10-Q</ix:nonnumeric>',
          f'<ix:nonnumeric name="dei:DocumentPeriodEndDate">{period}</ix:nonnumeric>',
          '<ix:nonnumeric name="dei:TradingSymbol">TEST</ix:nonnumeric>',
          '<xbrli:unit id="shares"><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unit>']
    for i,(cls,value,scale,decimals,day) in enumerate(classes):
        body += [f'<xbrli:context id="c{i}"><xbrli:entity><xbrli:identifier>{cik}</xbrli:identifier><xbrli:segment><xbrldi:explicitmember dimension="us-gaap:StatementClassOfStockAxis">us-gaap:CommonClass{cls}Member</xbrldi:explicitmember></xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>{day}</xbrli:instant></xbrli:period></xbrli:context>',
                 f'<ix:nonfraction name="dei:EntityCommonStockSharesOutstanding" contextref="c{i}" unitref="shares" scale="{scale}" decimals="{decimals}">{value}</ix:nonfraction>']
    return (''.join(body)+extra+'</body></html>').encode()

def extract(raw,**kw):
    return extract_cover_shares(raw,123,'TEST',kw.get('period','2026-09-30'),kw.get('filed','2026-11-04'),'2026-12-23',['A','B'])

class CoverShareTests(unittest.TestCase):
    def test_same_date_classes_sum(self):
        r=extract(document());self.assertEqual(r['shares'],120);self.assertFalse(r['rounded'])
    def test_scale_and_decimals_are_not_applied_twice(self):
        r=extract(document((('A',194,'6','-6','2026-11-20'),('B',44,'6','-6','2026-11-20'))),filed='2026-11-24')
        self.assertEqual(r['shares'],238000000);self.assertTrue(r['rounded'])
        self.assertEqual(r['maximum_rounding_uncertainty_shares'],1000000)
    def test_missing_or_future_class_cannot_be_ignored(self):
        with self.assertRaises(ValueError):extract(document((('A',100,'0','0','2026-10-28'),)))
        with self.assertRaises(ValueError):extract(document((('A',100,'0','0','2026-10-28'),('B',20,'0','0','2026-10-28'),('C',100,'0','0','2026-10-28'))))
    def test_different_dates_cannot_be_merged(self):
        with self.assertRaises(ValueError):extract(document((('A',100,'0','0','2026-10-28'),('B',20,'0','0','2026-10-27'))))
    def test_wrong_issuer_period_and_future_filing_rejected(self):
        for raw,kw in [(document(cik=999),{}),(document(period='2026-06-30'),{}),(document(),{'filed':'2026-12-22'})]:
            with self.assertRaises(ValueError):extract(raw,**kw)
    def test_conflicting_duplicate_share_count_blocks(self):
        with self.assertRaises(ValueError):extract(document((('A',100,'0','0','2026-10-28'),('A',101,'0','0','2026-10-28'),('B',20,'0','0','2026-10-28'))))
    def test_wrong_unit_and_decimal_transformation_rejected(self):
        with self.assertRaises(ValueError):extract(document().replace(b'xbrli:shares',b'iso4217:USD'))
        with self.assertRaises(ValueError):extract(document().replace(b'scale="0"',b'format="ixt:num-comma-decimal" scale="0"'))

def cash_payload(discontinued=0,other_accession=False,direct=None):
    a={'start':'2025-01-01','end':'2025-12-31','accn':'a','filed':'2026-02-04','form':'10-K','val':100}
    b={**a,'val':discontinued,'accn':'b' if other_accession else 'a'}
    tags={'NetCashProvidedByUsedInOperatingActivitiesContinuingOperations':{'units':{'USD':[a]}},
          'CashProvidedByUsedInOperatingActivitiesDiscontinuedOperations':{'units':{'USD':[b]}}}
    if direct is not None:tags['NetCashProvidedByUsedInOperatingActivities']={'units':{'USD':[{**a,'val':direct}]}}
    return {'facts':{'us-gaap':tags}}

class CFORepairTests(unittest.TestCase):
    def test_components_reconcile_and_original_is_immutable(self):
        p=cash_payload(-4);before=copy.deepcopy(p);result,evidence=reconcile_total_cfo(p)
        self.assertEqual(result['facts']['us-gaap']['NetCashProvidedByUsedInOperatingActivities']['units']['USD'][0]['val'],96)
        self.assertEqual(evidence[0]['filed'],'2026-02-04');self.assertEqual(p,before)
    def test_missing_component_not_assumed_zero(self):
        p=cash_payload();p['facts']['us-gaap']['CashProvidedByUsedInOperatingActivitiesDiscontinuedOperations']['units']['USD']=[]
        _,evidence=reconcile_total_cfo(p);self.assertEqual(evidence,[])
    def test_different_filings_not_combined(self):
        _,evidence=reconcile_total_cfo(cash_payload(other_accession=True));self.assertEqual(evidence,[])
    def test_conflicting_direct_total_blocks(self):
        with self.assertRaises(ValueError):reconcile_total_cfo(cash_payload(discontinued=-4,direct=100))

if __name__=='__main__':unittest.main()
