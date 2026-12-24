import sys
from pathlib import Path
from datetime import datetime
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'portfolio_portal'))
import pipeline_worker as worker


class MacroRefreshSchedule(unittest.TestCase):
    def test_release_changes_refresh_target_without_new_quote_day(self):
        macro = {'marketAsOf': '2026-11-20', 'macro_vintage_date': '2026-11-19',
                 'liveMacroPolicy': worker.LIVE_MACRO_POLICY, 'marketComplete':True}
        self.assertFalse(worker.macro_refresh_required(macro, datetime.fromisoformat('2026-11-20T21:59:59+00:00')))
        self.assertTrue(worker.macro_refresh_required(macro, datetime.fromisoformat('2026-11-20T22:00:00+00:00')))
        macro['macro_vintage_date'] = '2026-11-20'
        self.assertFalse(worker.macro_refresh_required(macro, datetime.fromisoformat('2026-11-23T22:00:00+00:00')))

    def test_completed_batch_does_not_fetch_sources_or_history(self):
        macro = {'marketAsOf': '2026-11-20', 'macro_vintage_date': '2026-11-20',
                 'liveMacroPolicy': worker.LIVE_MACRO_POLICY, 'marketComplete':True}
        snapshot = {'markets': {'US': {'macro': macro, 'stocks': [
            {'symbol':'AAPL','financial': {'date_basis': 'LIVE_OBSERVED_SEC'}}]}}}
        snapshot['markets']['TW'] = {'macro': macro, 'stocks': []}
        batch = {'day': '2026-11-20'}
        import json
        book = unittest.mock.Mock()
        book.values_get.side_effect = [
            {'values': []}, {'values': [['header'], ['US', '', '', '', '', '', '', '', json.dumps(batch)]]},
            {'values': []}, {'values': []}]
        client = unittest.mock.Mock()
        client.open_by_key.return_value = book
        with patch('research.decode_envelope', return_value={'snapshot': snapshot}), \
             patch.object(worker,'repair_saved_bank_basis',side_effect=lambda _b,_n,e:e),patch('pool_check.audit', return_value=None),patch('shared.qqq_pool.audit_qqq',return_value=None), \
             patch('taiwan_capture.recover_quotes', return_value=None), \
             patch.object(worker, 'get_json') as source, \
             patch.object(worker, 'latest_finance') as finance:
            worker.run_cycle(client, 'node', {})
        source.assert_not_called()
        finance.assert_not_called()
        self.assertEqual(book.values_get.call_count, 4)

    def test_retry_wait_is_pending_not_success_and_does_not_consume_attempt(self):
        import json
        from unittest.mock import Mock
        macro={'marketAsOf':'2026-12-01'}
        snapshot={'markets':{'US':{'macro':macro,'stocks':[{'symbol':'AAPL','financial':{'date_basis':'LIVE_OBSERVED_SEC'}}]},
                             'TW':{'macro':macro,'stocks':[]}}}
        batch={'day':'2026-12-02'}
        state={'bars':{'A':[]},'attemptDay':'2026-12-02','attempts':1,'nextRetry':2000}
        book=Mock();book.values_get.side_effect=[{'values':[]},
            {'values':[['header'],['US','','','','','','','',json.dumps(batch)]]},
            {'values':[]},{'values':[]},{'values':[['scope','part','parts','sha256','payload'],['runtime']]},{'values':[]}]
        client=Mock();client.open_by_key.return_value=book
        with patch('research.decode_envelope',return_value={'snapshot':snapshot}), \
             patch.object(worker,'repair_saved_bank_basis',side_effect=lambda _b,_n,e:e),patch('pool_check.audit',return_value=None),patch('shared.qqq_pool.audit_qqq',return_value=None),patch('taiwan_capture.recover_quotes',return_value=None), \
             patch.object(worker,'tab'),patch.object(worker,'unpack',return_value={'US':state}), \
             patch.object(worker.time,'time',return_value=1000),patch.object(worker,'latest_finance') as finance:
            self.assertFalse(worker.run_cycle(client,'node',{'US':{}}))
        self.assertEqual(state['attempts'],1);finance.assert_not_called()

    def test_new_partial_capture_is_selected_when_latest_complete_is_old(self):
        import json
        from unittest.mock import Mock
        batch={'market':'US','day':'2026-12-02','status':'PARTIAL_REFERENCE_QUOTES'}
        book=Mock();book.values_get.side_effect=[{'values':[['header'],['US','2026-12-02','PARTIAL_REFERENCE_QUOTES',89,87,1,'GTM','2026-12-02T22:04:00Z']]},
                                                {'values':[[json.dumps(batch)]]}]
        quotes=worker.include_partial_batches(book,{'US':{'day':'2026-12-01'}})
        self.assertEqual(quotes['US'],batch)
        self.assertEqual(book.values_get.call_count,2)


if __name__ == '__main__':
    unittest.main()
