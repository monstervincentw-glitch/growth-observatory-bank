import json,copy,unittest
from pathlib import Path
from shared.predictive_screening import preview_rows
class PredictiveScreening(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.block=json.loads((Path(__file__).parent/'fixtures/qqq-predictive-sample.json').read_text())
 def test_real_roster_and_pending_quotes_keep_a_forward_view(self):
  rows=preview_rows(self.block);self.assertEqual(len(rows),3)
  alab=next(r for r in rows if r['代號']=='ALAB');self.assertEqual(alab['_kind'],'buy_preview');self.assertIn('2026-12-23',alab['待更新項目']);self.assertEqual(alab['收盤核對結果'],'資料待補')
 def test_funding_exit_does_not_wait_for_missing_fundamentals(self):
  block=copy.deepcopy(self.block);block['macro']['decision']='red'
  self.assertTrue(all(r['_kind']=='exit' for r in preview_rows(block)))
 def test_no_data_is_never_fabricated_into_a_buy(self):
  ant=next(r for r in preview_rows(self.block) if r['代號']=='ANT');self.assertEqual(ant['_kind'],'unknown');self.assertIn('252',ant['待更新項目'])
if __name__=='__main__':unittest.main()
