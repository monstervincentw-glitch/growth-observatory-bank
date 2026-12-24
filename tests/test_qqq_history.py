import unittest
from performance.qqq_universe_history import require_historical_membership
class HistoryGateTests(unittest.TestCase):
 def fixture(self):
  return {"status":"VERIFIED_HISTORICAL_MEMBERSHIP","intervals":[{"from":"2006-01-03","through":"2006-01-06","symbols":[f"STOCK{i}" for i in range(100)],"basis":"HISTORICAL_POINT_IN_TIME","publishedAt":"2006-01-02T20:00:00-05:00","source":"https://example.test/dated-roster","sourceSha256":"a"*64}]}
 def test_unknown_history_and_live_snapshot_cannot_pass(self):
  for m in [{},{"status":"LIVE_OBSERVED"},{"status":"BLOCKED_MISSING_VERIFIED_HISTORICAL_MEMBERSHIP"}]:
   with self.assertRaises(ValueError):require_historical_membership(m,["2006-01-03"])
 def test_gap_and_lookahead_are_blocking(self):
  m=self.fixture()
  with self.assertRaises(ValueError):require_historical_membership(m,["2006-01-09"])
  m['intervals'][0]['publishedAt']='2026-12-24T00:00:00Z'
  with self.assertRaises(ValueError):require_historical_membership(m,["2006-01-03"])
 def test_dated_complete_membership_is_used_on_each_requested_session(self):
  m=self.fixture();s=require_historical_membership(m,["2006-01-03","2006-01-06"])
  self.assertEqual(len(s['2006-01-03']),100)
