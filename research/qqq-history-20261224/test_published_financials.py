"""Whole-object reuse must preserve missing data, identity and availability."""
import copy,unittest
from review_published_financials import select_whole_object,digest

def stock():
    return {'symbol':'TEST','key':'US:TEST','market':'US','cik':123,'currency':'USD',
            'financialObservedAt':'2026-12-24T02:30:00Z','financial':{
                'financial_status':'ok','latest_period':'2026-09-30','max_input_filed':'2026-11-01',
                'financial_event_date':'2026-11-01','revenue_growth':.2,'quarterly_growth':.1,
                'growth_acceleration':0.,'operating_margin':.1,'cfo_margin':.1,'revenue_ttm':100,
                'shares':None,'shares_date':None,'financial_age_days':84}}

class PublishedReuseTests(unittest.TestCase):
    def test_reuse_is_whole_object_and_does_not_fill_missing_shares(self):
        s=stock();original=copy.deepcopy(s)
        raw={'latest_period':'2026-06-30','shares':999,'shares_date':'2026-06-30'}
        d=select_whole_object('TEST',123,s,raw,'2026-12-23')
        self.assertTrue(d['reuse']);self.assertIsNone(d['financial']['shares'])
        self.assertEqual(d['financial_sha256'],digest(original['financial']))
        self.assertFalse(d['classification']['fields_complete'])
        self.assertEqual(s,original)
        d['financial']['shares']=10;self.assertIsNone(s['financial']['shares'])
    def test_wrong_issuer_market_currency_and_symbol_never_reused(self):
        for key,value in [('cik',999),('market','TW'),('currency','EUR'),('symbol','OTHER')]:
            s=stock();s[key]=value
            self.assertFalse(select_whole_object('TEST',123,s,{'latest_period':'2026-06-30'},'2026-12-23')['reuse'])
    def test_new_report_cannot_be_used_before_its_filing_clock(self):
        s=stock();s['financial']['max_input_filed']='2026-12-22'
        self.assertFalse(select_whole_object('TEST',123,s,{},'2026-12-23')['reuse'])
    def test_equal_or_older_period_does_not_replace_raw_data(self):
        for period in ('2026-09-30','2026-12-31'):
            self.assertFalse(select_whole_object('TEST',123,stock(),{'latest_period':period},'2026-12-23')['reuse'])
    def test_future_period_and_event_day_are_rejected(self):
        for key,value in [('latest_period','2026-12-31'),('financial_event_date','2026-12-24')]:
            s=stock();s['financial'][key]=value
            self.assertFalse(select_whole_object('TEST',123,s,{},'2026-12-23')['reuse'])

if __name__=='__main__':unittest.main()
