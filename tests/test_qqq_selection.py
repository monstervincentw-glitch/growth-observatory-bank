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


class AcquisitionPlanTests(unittest.TestCase):
 def fixture(self):
  return {'selectionPolicy':'qqq-current-v1','sourceAsOf':'2026-12-22','latestQQQSymbols':['ANT'],
          'members':[{'symbol':'ANT','eligibleAfter':'2026-12-24'}]}
 def test_future_close_and_stale_source_make_zero_work(self):
  from shared.pool_membership import collectible_members
  p=self.fixture()
  self.assertEqual(collectible_members(p,'2026-12-23'),[])
  self.assertEqual([m['symbol'] for m in collectible_members(p,'2026-12-24')],['ANT'])
  self.assertEqual(collectible_members(p,'2027-01-04'),[])
 def test_reserved_today_and_removed_member_are_not_reselected(self):
  from shared.pool_membership import collectible_members
  p=self.fixture();p['members'][0]['lastAttemptDay']='2026-12-24'
  self.assertEqual(collectible_members(p,'2026-12-24'),[])
  p['members'][0].pop('lastAttemptDay');p['latestQQQSymbols']=[]
  self.assertEqual(collectible_members(p,'2026-12-24'),[])
