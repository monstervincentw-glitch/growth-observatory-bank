"""Period, filing-time and currency behavior; all tests are offline."""
import copy
import unittest
from ifrs_adapter import extract_rows,known_rows,quarters,snapshot,ConflictingFacts

def fact(start,end,value,filed='2026-02-01',accn='report',form='40-F'):
    return {'start':start,'end':end,'val':value,'filed':filed,'accn':accn,'form':form}

def payload(revenue,cfo=None,operating=None,unit='USD'):
    tags={'Revenue':{'units':{unit:revenue}}}
    if cfo is not None:tags['CashFlowsFromUsedInOperatingActivities']={'units':{unit:cfo}}
    if operating is not None:tags['ProfitLossFromOperatingActivities']={'units':{unit:operating}}
    return {'cik':123,'entityName':'Fixture','facts':{'ifrs-full':tags}}

class IFRSAdapterTests(unittest.TestCase):
    def test_first_quarter_derived_only_after_same_filing_arrives(self):
        p=payload([fact('2025-01-01','2025-06-30',300,filed='2025-08-07'),
                   fact('2025-04-01','2025-06-30',160,filed='2025-08-07')])
        rows,_=extract_rows(p)
        self.assertEqual(quarters(rows,'revenue','2025-08-08'),[])
        q=quarters(rows,'revenue','2025-08-09')
        self.assertEqual([(r['start'],r['end'],r['value']) for r in q],
                         [('2025-01-01','2025-03-31',140),('2025-04-01','2025-06-30',160)])
        self.assertEqual(q[0]['filed'],'2025-08-07')
        self.assertEqual(len(q[0]['evidence']),2)
    def test_half_year_and_annual_never_become_four_quarters(self):
        p=payload([fact('2025-01-01','2025-06-30',300),fact('2025-01-01','2025-12-31',700)])
        rows,_=extract_rows(p)
        self.assertEqual(quarters(rows,'revenue','2026-02-03'),[])
        self.assertEqual(snapshot(p,'2026-02-03')['financial_status'],'insufficient_quarterly_revenue')
    def test_currency_is_explicit_and_cannot_be_mixed(self):
        p=payload([fact('2025-01-01','2025-03-31',100)],unit='EUR')
        p['facts']['ifrs-full']['Revenue']['units']['USD']=[fact('2025-04-01','2025-06-30',120)]
        rows,_=extract_rows(p)
        self.assertEqual([r['unit'] for r in quarters(rows,'revenue','2026-02-03','EUR')],['EUR'])
        self.assertEqual([r['unit'] for r in quarters(rows,'revenue','2026-02-03','USD')],['USD'])
    def test_mixed_accession_ytd_subtraction_is_not_accepted(self):
        p=payload([fact('2025-01-01','2025-06-30',300,accn='new'),
                   fact('2025-01-01','2025-03-31',140,accn='old')])
        rows,_=extract_rows(p)
        self.assertEqual(len(quarters(rows,'revenue','2026-02-03')),1)
    def test_conflicting_same_date_values_block(self):
        p=payload([fact('2025-01-01','2025-03-31',100),fact('2025-01-01','2025-03-31',101,accn='other')])
        self.assertEqual(snapshot(p,'2026-02-03')['financial_status'],'conflicting_source_facts')
    def test_new_restated_value_does_not_change_old_snapshot(self):
        p=payload([fact('2025-01-01','2025-03-31',100,filed='2025-05-01'),
                   fact('2025-01-01','2025-03-31',999,filed='2026-02-01',accn='restatement')])
        rows,_=extract_rows(p)
        self.assertEqual(quarters(rows,'revenue','2025-05-03')[0]['value'],100)
        self.assertEqual(quarters(rows,'revenue','2026-02-03')[0]['value'],999)
    def eight_quarters(self):
        periods=[('2024-01-01','2024-03-31'),('2024-04-01','2024-06-30'),
                 ('2024-07-01','2024-09-30'),('2024-10-01','2024-12-31'),
                 ('2025-01-01','2025-03-31'),('2025-04-01','2025-06-30'),
                 ('2025-07-01','2025-09-30'),('2025-10-01','2025-12-31')]
        return [fact(a,b,100+i*10) for i,(a,b) in enumerate(periods)]
    def test_exact_period_matching_required_for_margin(self):
        revenue=self.eight_quarters();op=copy.deepcopy(revenue)
        for r in op:r['val']/=10
        op[-1]['start']='2025-11-01' # Same quarter end, different interval.
        p=payload(revenue,cfo=copy.deepcopy(revenue),operating=op)
        result=snapshot(p,'2026-02-03')
        self.assertEqual(result['financial_status'],'ok')
        self.assertNotIn('operating_margin',result)
        self.assertEqual(result['cfo_margin'],1)
    def test_noncontiguous_eight_quarters_are_blocked(self):
        revenue=self.eight_quarters();revenue[-1]['start']='2025-11-01'
        result=snapshot(payload(revenue),'2026-02-03')
        self.assertEqual(result['financial_status'],'noncontiguous_quarterly_revenue')
    def test_invalid_values_future_periods_and_eps_shares_not_used(self):
        p=payload([fact('2027-01-01','2027-03-31',100),fact('2025-01-01','2025-03-31',float('nan'))])
        p['facts']['ifrs-full']['WeightedAverageNumberOfOrdinarySharesOutstanding']={'units':{'shares':[
            fact('2025-01-01','2025-12-31',1000)]}}
        rows,rejected=extract_rows(p)
        self.assertEqual(known_rows(rows,'revenue','2026-02-03'),[])
        self.assertEqual(known_rows(rows,'shares','2026-02-03'),[])
        self.assertEqual(len(rejected),1)
    def test_full_snapshot_has_source_dates_and_no_production_approval(self):
        revenue=self.eight_quarters()
        result=snapshot(payload(revenue,cfo=revenue,operating=revenue),'2026-02-03')
        self.assertEqual(result['financial_status'],'ok')
        self.assertEqual(result['revenue_ttm'],sum(r['val'] for r in revenue[-4:]))
        self.assertEqual(result['max_input_filed'],'2026-02-01')
        self.assertFalse(result['production_admission_approved'])

if __name__=='__main__':unittest.main()
