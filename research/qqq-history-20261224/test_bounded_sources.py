from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch
import io,json,tempfile,unittest
import bounded_sources

class PersistentBudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name);(self.base/'results').mkdir()
        (self.base/'results/request-ledger.json').write_text(json.dumps({'market_data_api_requests':{}}))
        self.patch=patch.object(bounded_sources,'ROOT',self.base);self.patch.start();self.inputs=self.base/'inputs'
    def tearDown(self):self.patch.stop();self.temp.cleanup()
    def test_two_steps_share_one_budget_and_cache_uses_zero(self):
        with patch.object(bounded_sources,'urlopen',side_effect=lambda *a,**k:io.BytesIO(b'{}')) as request:
            a=bounded_sources.BoundedSources(self.inputs,'test',2)
            a.fetch('https://data.sec.gov/a.json','a.json','identity')
            b=bounded_sources.BoundedSources(self.inputs,'test',2)
            b.fetch('https://www.sec.gov/b.htm','b.htm')
            b.fetch('https://www.sec.gov/c.htm','c.htm')
            b.fetch('https://data.sec.gov/a.json','a.json','identity')
            self.assertEqual(request.call_count,2);self.assertEqual(b.batch['external_requests'],2)
    def test_rate_limit_stops_next_phase_and_does_not_retry(self):
        with patch.object(bounded_sources,'urlopen',side_effect=HTTPError('https://www.sec.gov/a',429,'limit',{},None)) as request:
            a=bounded_sources.BoundedSources(self.inputs,'first',8)
            a.fetch('https://www.sec.gov/a','a')
            b=bounded_sources.BoundedSources(self.inputs,'second',8)
            b.fetch('https://www.sec.gov/b','b')
            self.assertEqual(request.call_count,1);self.assertEqual(b.batch['external_requests'],0)

if __name__=='__main__':unittest.main()
