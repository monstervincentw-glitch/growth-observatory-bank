import copy,json,gzip,unittest
from pathlib import Path
from shared.qqq_pool import audit_qqq
from shared.pool_membership import selection_allowed,validate_membership
ROOT=Path(__file__).resolve().parents[1]
class SelectionTests(unittest.TestCase):
 def test_same_day_migration_reuses_verified_list_without_network(self):
  s=json.loads(gzip.decompress((ROOT/'data/snapshot.json.gz').read_bytes()))
  raw=json.loads((ROOT/'docs/qqq-holdings-20261222.json').read_text())
  s=audit_qqq(s,'2026-12-24T02:00:00Z',lambda:raw,lambda:{})
  pool=s['markets']['US']['macro']['researchPool']
  for k in ['selectionPolicy','universeVersion','selectionConfiguredAt','selectionSymbols','selectionHistory']:pool.pop(k,None)
  def fail():raise AssertionError('duplicate source request')
  migrated=audit_qqq(s,'2026-12-24T03:00:00Z',fail,fail)
  b=migrated['markets']['US'];p=b['macro']['researchPool']
  self.assertEqual(len(p['latestQQQSymbols']),101)
  self.assertEqual(len(p['selectionHistory'][-1]['removed']),51)
  self.assertEqual(validate_membership('US',b['stocks'],b['macro'],migrated['generatedAt']),89)
  b['macro']['marketAsOf']='2026-12-23'
  for stock in b['stocks']:
   self.assertEqual(selection_allowed(stock,b['macro']),stock['symbol'] in p['latestQQQSymbols'])
  self.assertEqual(migrated['markets']['TW'],s['markets']['TW'])
 def test_failed_initial_source_does_not_repeat_same_day(self):
  s=json.loads(gzip.decompress((ROOT/'data/snapshot.json.gz').read_bytes()))
  s=audit_qqq(s,'2026-12-24T02:00:00Z',lambda:{})
  def fail():raise AssertionError('source retry')
  self.assertIsNone(audit_qqq(s,'2026-12-24T03:00:00Z',fail,fail))
