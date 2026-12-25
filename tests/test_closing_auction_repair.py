import copy
import importlib.util
from pathlib import Path
import unittest
spec=importlib.util.spec_from_file_location('repair',Path(__file__).parents[1]/'portfolio_portal/closing_auction_repair.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class RecoveryBudget(unittest.TestCase):
 def snapshot(self):
  member=dict(symbol='ABNB',lastAttemptDay=m.DAY,eligibleAfter=m.DAY,reasons=['最新完整行情 2026-12-23，目標 2026-12-24 尚待補齊'])
  return {'markets':{'US':{'stocks':[],'macro':{'marketAsOf':m.DAY,'researchPool':{'selectionPolicy':'qqq-current-v1','latestQQQSymbols':['ABNB'],'members':[member]}}}}}
 def test_only_missing_close(self):
  s=self.snapshot();self.assertEqual(len(m.candidates(s)),1)
  for field,value in [('eligibleAfter','2026-12-25'),('lastAttemptDay','2026-12-23'),('reasons',['財報不足']),(m.KEY,{'at':'saved'})]:
   x=copy.deepcopy(s);x['markets']['US']['macro']['researchPool']['members'][0][field]=value;self.assertEqual(m.candidates(x),[])
 def test_observed_or_another_day_is_never_retried(self):
  s=self.snapshot();s['markets']['US']['stocks']=[{'symbol':'ABNB'}];self.assertEqual(m.candidates(s),[])
  s=self.snapshot();s['markets']['US']['macro']['marketAsOf']='2026-12-25';self.assertEqual(m.candidates(s),[])
if __name__=='__main__':unittest.main()
