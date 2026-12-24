"""Latest-input audit safety: current issuer, timing, freshness and missing data."""
import copy,unittest
from audit_current_financials import metadata,choose_sources,classify,formal_quote_available

def revenue(end,filed):
    return {'start':end[:4]+'-01-01','end':end,'filed':filed,'form':'10-Q','val':100}

def complete():
    return {'financial_status':'ok','revenue_growth':-.1,'quarterly_growth':-.2,
            'growth_acceleration':-.3,'operating_margin':.1,'cfo_margin':.2,
            'revenue_ttm':100,'shares':20,'financial_age_days':84,
            'latest_period':'2026-09-30','max_input_filed':'2026-11-01','shares_date':'2026-10-01'}

def record(period,filed,sha='source'):
    return {'metadata':{'latest_known_revenue_period':period,'latest_known_revenue_filed':filed,
                        'known_revenue_source_rows':8},'sha256':sha}

class LatestAuditTests(unittest.TestCase):
    def test_future_filings_and_periods_do_not_choose_a_source(self):
        p={'facts':{'us-gaap':{'Revenues':{'units':{'USD':[
            revenue('2026-09-30','2026-11-01'),revenue('2026-12-31','2026-12-20'),
            revenue('2026-11-30','2026-12-23')]}}}}}
        m=metadata(p,'2026-12-23')
        self.assertEqual(m['latest_known_revenue_period'],'2026-09-30')
        self.assertEqual(m['known_revenue_source_rows'],1)
    def test_recycled_ticker_does_not_match_current_cik(self):
        old=record('2026-09-30','2026-11-01')
        result=choose_sources(['MNST'],{'MNST':865752},{1020416:[old]})
        self.assertEqual(result,{})
    def test_same_issuer_facts_can_be_reused_without_price_alias(self):
        company=record('2026-09-30','2026-11-01')
        result=choose_sources(['GOOG','GOOGL'],{'GOOG':1652044,'GOOGL':1652044},{1652044:[company]})
        self.assertEqual(set(result),{'GOOG','GOOGL'})
        self.assertNotIn('price',result['GOOG'])
    def test_more_complete_old_snapshot_cannot_replace_new_source(self):
        old=record('2026-06-30','2026-08-01','old');old['complete']=True
        new=record('2026-09-30','2026-11-01','new');new['complete']=False
        result=choose_sources(['TEST'],{'TEST':123},{123:[old,new]})
        self.assertEqual(result['TEST']['sha256'],'new')
    def test_fields_are_not_a_fundamental_pass(self):
        f=complete();result=classify(f,'2026-12-23',['USD'])
        self.assertTrue(result['fields_and_age_ok']) # Negative growth is data, not a missing field.
        self.assertNotIn('buy_ready',result)
    def test_180_day_boundary_is_enforced(self):
        f=complete();f.update(financial_age_days=180,shares_date='2026-06-26')
        self.assertTrue(classify(f,'2026-12-23',['USD'])['fields_and_age_ok'])
        f['financial_age_days']=181
        self.assertFalse(classify(f,'2026-12-23',['USD'])['fields_and_age_ok'])
        f.update(financial_age_days=180,shares_date='2026-06-25')
        self.assertFalse(classify(f,'2026-12-23',['USD'])['fields_and_age_ok'])
    def test_missing_shares_stays_incomplete_and_currency_is_not_converted(self):
        f=complete();f.pop('shares');f.pop('shares_date')
        result=classify(f,'2026-12-23',['USD'])
        self.assertFalse(result['fields_complete']);self.assertIn('shares',result['missing'])
        result=classify({'financial_status':'insufficient_quarterly_revenue'},'2026-12-23',['EUR'])
        self.assertEqual(result['status'],'幣別／可比季度待補')
    def test_future_max_input_filed_is_rejected(self):
        f=complete();f['max_input_filed']='2026-12-22'
        with self.assertRaises(ValueError):classify(f,'2026-12-23',['USD'])
    def test_saved_formal_quote_reuse_requires_same_close_and_validation(self):
        stock={'integrity':True,'priceDate':'2026-12-23','close':100,
               'priceValidation':{'cutoff':'2026-12-23'}}
        self.assertTrue(formal_quote_available(stock,'2026-12-23'))
        for field,value in [('priceDate','2026-12-22'),('sourceError','provider unavailable'),
                            ('integrity',False),('marketEvent',{'type':'halt'}),('close',None)]:
            changed={**stock,field:value}
            self.assertFalse(formal_quote_available(changed,'2026-12-23'))
        self.assertFalse(formal_quote_available({**stock,'priceValidation':{}},'2026-12-23'))

if __name__=='__main__':unittest.main()
