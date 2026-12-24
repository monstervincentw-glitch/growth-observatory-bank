import copy
import gzip
import json
from pathlib import Path
import unittest
from shared.qqq_pool import audit_qqq,parse_holdings
from shared.pool_membership import validate_membership,pool_rows

ROOT=Path(__file__).resolve().parents[1]
STAMP='2026-12-24T02:00:00+00:00'
class QQQPoolTests(unittest.TestCase):
    def setUp(self):
        self.snapshot=json.loads(gzip.decompress((ROOT/'data/snapshot.json.gz').read_bytes()))
        self.payload=json.loads((ROOT/'docs/qqq-holdings-20261222.json').read_text())
    def enrolled(self):
        return audit_qqq(self.snapshot,STAMP,lambda:self.payload,lambda:{'0':{'ticker':'ANT','cik_str':2130357}})
    def test_issuer_batch_filters_cash_futures_and_enrolls_all_missing_stocks(self):
        after=self.enrolled();b=after['markets']['US'];p=b['macro']['researchPool']
        self.assertEqual(len(p['members']),63)
        self.assertIn('ANT',{m['symbol'] for m in p['members']})
        self.assertNotIn('NQH7',{m['symbol'] for m in p['members']})
        self.assertEqual(b['stocks'],self.snapshot['markets']['US']['stocks'])
        self.assertEqual(after['markets']['TW'],self.snapshot['markets']['TW'])
        self.assertEqual(validate_membership('US',b['stocks'],b['macro'],after['generatedAt']),89)
        self.assertEqual(next(r for r in pool_rows(b) if r['代號']=='ANT')['狀態'],'追蹤中・資料待補')
    def test_published_pool_status_renders_when_legacy_reference_is_absent(self):
        import importlib.util
        from unittest.mock import Mock
        source=ROOT/'shared/pool_check.py'
        if not source.exists():source=ROOT/'portfolio_portal/pool_check.py'
        spec=importlib.util.spec_from_file_location('render_pool_status',source)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        snapshot=self.enrolled()
        snapshot['markets']['US']['macro']['poolCheck'].pop('ruleReference',None)
        view=Mock()
        module.render_checks(view,snapshot)
        self.assertTrue(view.caption.called)

    def test_same_day_reuses_saved_check_and_never_calls_sources(self):
        after=self.enrolled()
        fail=lambda:self.fail('duplicate source request')
        self.assertIsNone(audit_qqq(after,'2026-12-24T06:00:00+00:00',fail,fail))
    def test_failed_or_stale_source_preserves_all_members(self):
        before=self.enrolled()
        for payload in ({},dict(self.payload,totalNumberOfHoldings=0),dict(self.payload,effectiveBusinessDate='2026-11-01')):
            after=audit_qqq(before,'2026-12-25T02:00:00+00:00',lambda:payload)
            self.assertEqual(after['markets']['US']['macro']['researchPool']['members'],before['markets']['US']['macro']['researchPool']['members'])
            self.assertTrue(after['markets']['US']['macro']['researchPool']['sourceError'])
    def test_removed_source_constituent_remains_tracked(self):
        before=self.enrolled();p=copy.deepcopy(self.payload)
        # An actual replacement preserves total count/weight while a former member remains enrolled.
        item=next(r for r in p['holdings'] if r.get('ticker')=='ANT');item.update(ticker='NEW',issuerName='New issuer')
        after=audit_qqq(before,'2026-12-25T02:00:00+00:00',lambda:p,lambda:{})
        members={m['symbol']:m for m in after['markets']['US']['macro']['researchPool']['members']}
        self.assertIn('ANT',members);self.assertFalse(members['ANT']['inLatestQQQ']);self.assertIn('NEW',members)
    def test_duplicate_partial_wrong_fund_and_future_sources_rejected(self):
        for mode in ('duplicate','partial','identity','future'):
            p=copy.deepcopy(self.payload)
            if mode=='duplicate':p['holdings'][1]['ticker']=p['holdings'][0]['ticker']
            elif mode=='partial':p['holdings']=p['holdings'][:20];p['totalNumberOfHoldings']=20
            elif mode=='identity':p['cusip']='QQQM'
            else:p['effectiveBusinessDate']='2026-12-25'
            with self.assertRaises((ValueError,KeyError)):parse_holdings(p,STAMP)
    def test_manifest_cannot_hide_missing_baseline_or_backfill_new_stock(self):
        after=self.enrolled();b=after['markets']['US']
        bad=copy.deepcopy(b);bad['stocks'].pop();bad['macro']['researchPool']['observationSymbols']=sorted(s['symbol'] for s in bad['stocks'])
        with self.assertRaises(ValueError):validate_membership('US',bad['stocks'],bad['macro'],STAMP)
        bad=copy.deepcopy(b);new=copy.deepcopy(bad['stocks'][0]);new['symbol']='ANT';bad['stocks'].append(new)
        bad['macro']['researchPool']['observationSymbols']=sorted(s['symbol'] for s in bad['stocks'])
        with self.assertRaises(ValueError):validate_membership('US',bad['stocks'],bad['macro'],STAMP)

if __name__=='__main__':unittest.main()
