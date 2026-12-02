import unittest
from unittest.mock import patch
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'portfolio_portal'))
from nav_recovery import plan, sessions


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.p=[dict(id='p',market='TW')]
        self.t=[dict(id='d',portfolio_id='p',trade_date='2026-11-25',at='2026-11-25',action='DEPOSIT',cash_amount='1000'),
                dict(id='b',portfolio_id='p',trade_date='2026-11-26',at='2026-11-26',action='BUY',symbol='TEST',quantity='2',price='100',fee='1')]
        self.a={'stocks':{'TEST':{'bars':[{'date':d,'close':110} for d in sessions('2026-11-25','2026-12-01')]}}}
    def test_expected_sessions_exclude_weekends(self):
        self.assertEqual(sessions('2026-11-25','2026-12-01'),['2026-11-25','2026-11-26','2026-11-27','2026-11-30','2026-12-01'])
    def test_backfill_rebuilds_cash_and_ignores_future_trade(self):
        rows,pending=plan(self.p,self.t,[],'2026-12-01',lambda d:self.a)
        self.assertFalse(pending)
        self.assertEqual(rows[0]['nav'],1000)
        self.assertEqual(rows[1]['cash'],799)
        self.assertEqual(rows[1]['nav'],1019)
    def test_existing_nav_never_replaced_and_second_run_is_empty(self):
        history=[dict(portfolio_id='p',date='2026-11-25',nav='999')]
        rows,_=plan(self.p,self.t,history,'2026-12-01',lambda d:self.a)
        self.assertNotIn('2026-11-25',[r['session_date'] for r in rows])
        history.extend(dict(portfolio_id='p',date=r['session_date']) for r in rows)
        self.assertEqual(plan(self.p,self.t,history,'2026-12-01',lambda d:self.a),([],[]))
    def test_missing_price_fails_day_and_remains_retryable(self):
        self.a['stocks']['TEST']['bars']=[b for b in self.a['stocks']['TEST']['bars'] if b['date']!='2026-11-30']
        rows,pending=plan(self.p,self.t,[],'2026-12-01',lambda d:self.a)
        self.assertEqual(pending,['2026-11-30'])
        self.assertNotIn('2026-11-30',[r['session_date'] for r in rows])
    def test_later_saved_close_does_not_hide_earlier_gap(self):
        history=[dict(portfolio_id='p',date=d) for d in ['2026-11-25','2026-11-26','2026-11-27','2026-12-01']]
        rows,pending=plan(self.p,self.t,history,'2026-12-01',lambda d:self.a)
        self.assertEqual([r['session_date'] for r in rows],['2026-11-30'])
        self.assertFalse(pending)

    def test_latest_archive_lag_does_not_block_older_gaps(self):
        def load(day):
            if day=='2026-12-01':raise ValueError('Not published yet')
            return self.a
        rows,pending=plan(self.p,self.t,[],'2026-12-01',load)
        self.assertIn('2026-11-30',[r['session_date'] for r in rows])
        self.assertEqual(pending,['2026-12-01'])

if __name__=='__main__':unittest.main()


def test_successful_noop_reuses_batch_without_extra_nav_read():
    from unittest.mock import Mock, patch
    from nav_recovery import run
    store = Mock()
    store.client = Mock()
    raw = {'portfolios':[{'id':'p','market':'TW'}], 'transactions':[], 'nav':[]}
    snapshot = {'markets':{'TW':{'macro':{'marketAsOf':'2026-12-02'},'stocks':[]}}}
    with patch('nav_recovery.plan',return_value=([],[])):
        result = run(store,snapshot,records=raw)
    assert result['status'] == 'COMPLETE'
    assert result['added'] == 0
    store.nav_snapshots.assert_not_called()
    store.read_snapshot.assert_not_called()
    store.record_nav_snapshot.assert_not_called()
