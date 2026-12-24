import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from us_continuation_recovery import main,taiwan_files
class USRecoveryTests(unittest.TestCase):
 def fixture(self,errors):
  temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name);inputs=root/'inputs';output=root/'output';inputs.mkdir();output.mkdir()
  (inputs/'attempts.json').write_text('{"US":{"status":"published"}}')
  (output/'status.json').write_text('{"results":{"TW":{"status":"VERIFIED","through":"2026-12-24"},"ETF":{"status":"NO_NEW_DATA"},"US":{"status":"WAITING_FOR_CONTINUITY"}}}')
  (inputs/'financial-versions').mkdir();(inputs/'financial-versions/TW.json').write_text('{"unchanged":true}')
  (output/'primary/TW').mkdir(parents=True);(output/'primary/TW/release.json').write_text('{"through":"2026-12-24"}')
  before=taiwan_files(inputs),taiwan_files(output)
  entry={'batch':'test','snapshot':{'markets':{'US':{'macro':{'marketAsOf':'2026-12-23'}}}}}
  def source(*args,**kwargs):
   e=errors.pop(0);(inputs/'continuation-quotes.json').write_text(json.dumps({'errors':e,'bars':{}}))
  return inputs,output,before,entry,source
 def test_only_us_is_calculated_and_tw_files_and_status_are_preserved(self):
  a,b,before,entry,source=self.fixture([{}])
  with patch('sys.argv',['recover',str(a),str(b),'--run','test']),patch('us_continuation_recovery.research_release',return_value=entry),patch('us_continuation_recovery.subprocess.run',side_effect=source),patch('us_continuation_recovery.build_market') as build,patch('us_continuation_recovery.primary',return_value={'through':'2026-12-23','status':'VERIFIED'}) as primary,patch('us_continuation_recovery.mark_valuation',return_value='2026-12-23') as value,patch('us_continuation_recovery.continue_three_reports',return_value={'through':'2026-12-23','status':'VERIFIED'}):
   main();self.assertEqual(build.call_args.args[4],'US');self.assertEqual(primary.call_args.args[-1],'US');self.assertEqual(value.call_args.args[-1],'US')
  self.assertEqual((taiwan_files(a),taiwan_files(b)),before);self.assertEqual(json.loads((b/'status.json').read_text())['results']['TW']['through'],'2026-12-24')
 def test_budget_checkpoint_continues_but_source_failure_is_not_retried(self):
  for errors,success,count in [([{'US':'US_RECOVERY_BATCH_BUDGET'},{}],True,2),([{'US':'403 rejected'}],False,1)]:
   a,b,before,entry,source=self.fixture(errors)
   with patch('sys.argv',['recover',str(a),str(b),'--run','test']),patch('us_continuation_recovery.research_release',return_value=entry),patch('us_continuation_recovery.subprocess.run',side_effect=source) as runs,patch('us_continuation_recovery.build_market'),patch('us_continuation_recovery.primary',return_value={'through':'2026-12-23','status':'VERIFIED'}),patch('us_continuation_recovery.mark_valuation',return_value='2026-12-23'),patch('us_continuation_recovery.continue_three_reports',return_value={'through':'2026-12-23','status':'VERIFIED'}):
    if success:main()
    else:
     with self.assertRaises(ValueError):main()
    self.assertEqual(runs.call_count,count)
   self.assertEqual((taiwan_files(a),taiwan_files(b)),before)
if __name__=='__main__':unittest.main()
