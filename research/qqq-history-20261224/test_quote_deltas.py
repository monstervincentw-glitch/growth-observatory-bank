"""Offline checks for one-session quote repair, budgets and failed responses."""
from pathlib import Path
from datetime import datetime,timezone
import copy,csv,json,os,shutil,subprocess,sys,tempfile,unittest
from acquire_quote_deltas import validate_delta

ROOT=Path(__file__).resolve().parent
STAMP=int(datetime(2026,12,23,14,30,tzinfo=timezone.utc).timestamp())

def chart(symbol='TESTA'):
    return {'chart':{'error':None,'result':[{'meta':{'symbol':symbol,'currency':'USD'},
            'timestamp':[STAMP],'indicators':{'quote':[{'open':[100.0],'high':[102.0],
            'low':[99.0],'close':[101.0],'volume':[100000]}]}}]}}

class QuoteDeltaTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
        self.root=self.base/'repo/research/job';self.root.mkdir(parents=True)
        self.out=self.root/'results';self.out.mkdir();docs=self.base/'repo/docs';docs.mkdir()
        shutil.copy2(ROOT/'acquire_quote_deltas.py',self.root)
        symbols=['TESTA','TESTB']+[f'X{i:03}' for i in range(99)]
        (docs/'qqq-holdings-20261222.json').write_text(json.dumps({'holdings':[
            {'ticker':s,'securityTypeCode':'COM','cusip':s+'-CUSIP'} for s in symbols]}))
        self.rows=[{'代號':s,'檢查收盤':'2026-12-23','指定收盤行情已有保存來源':'否' if s in symbols[:2] else '是',
                    'SEC身分CIK':'123','研究行情快取最新日':'2026-12-22'} for s in symbols]
        self.write_rows()
        self.inputs=self.base/'inputs';self.inputs.mkdir()
        (self.out/'request-ledger.json').write_text(json.dumps({'market_data_api_requests':{'price':0,'financial':0,'identity':0}}))
        self.calls=self.base/'calls.txt';self.mock=self.base/'mock';self.mock.mkdir()
        (self.mock/'sitecustomize.py').write_text('''
import io,json,os
from urllib.error import HTTPError
import urllib.request
def fake(request,timeout=None):
 with open(os.environ['TEST_CALLS'],'a') as f:f.write(request.full_url+'\\n')
 mode=os.environ['TEST_MODE']
 if mode=='forbidden':raise AssertionError('Unexpected network request')
 if mode=='rate_limit':raise HTTPError(request.full_url,429,'limit',{},None)
 symbol=request.full_url.split('/finance/chart/')[1].split('?')[0]
 data=json.loads(os.environ['TEST_CHART']);data['chart']['result'][0]['meta']['symbol']=symbol
 if mode=='wrong_day':data['chart']['result'][0]['timestamp'][0]-=86400
 return io.BytesIO(json.dumps(data).encode())
urllib.request.urlopen=fake
''')
    def tearDown(self):self.temp.cleanup()
    def write_rows(self):
        with (self.out/'QQQ_101_Latest_Data_Audit_20261224.csv').open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(self.rows[0]));w.writeheader();w.writerows(self.rows)
    def run_batch(self,mode,budget=8,check=True):
        env=dict(os.environ,PYTHONPATH=str(self.mock),TEST_MODE=mode,TEST_CALLS=str(self.calls),TEST_CHART=json.dumps(chart()))
        r=subprocess.run([sys.executable,str(self.root/'acquire_quote_deltas.py'),str(self.inputs),
                          '--max-requests',str(budget)],env=env,capture_output=True,text=True,timeout=15)
        if check:self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        return json.loads((self.out/'acquisition-phase-05.json').read_text()) if r.returncode==0 else r
    def test_wrong_session_currency_symbol_and_incomplete_ohlcv_rejected(self):
        for change in ('day','currency','symbol','null','bounds'):
            data=chart();r=data['chart']['result'][0]
            if change=='day':r['timestamp'][0]-=86400
            elif change=='currency':r['meta']['currency']='EUR'
            elif change=='symbol':r['meta']['symbol']='OTHER'
            elif change=='null':r['indicators']['quote'][0]['close']=[None]
            else:r['indicators']['quote'][0]['high']=[50]
            with self.assertRaises(ValueError):validate_delta(data,'TESTA','2026-12-23')
    def test_success_is_one_session_and_rerun_is_zero_requests(self):
        batch=self.run_batch('success')
        self.assertEqual((batch['external_requests'],batch['successes']),(2,2))
        for s in ('TESTA','TESTB'):
            p=self.inputs/f'public-missing-prices/quote-deltas/2026-12-23/{s}_chart.json'
            self.assertTrue(p.exists());self.assertTrue(p.with_suffix('.json.meta.json').exists())
        batch=self.run_batch('forbidden')
        self.assertEqual(batch['external_requests'],0);self.assertEqual(len(batch['cache_reused']),2)
        self.assertEqual(len(self.calls.read_text().splitlines()),2)
    def test_hard_budget_defers_other_symbols(self):
        batch=self.run_batch('success',1)
        self.assertEqual(batch['external_requests'],1)
        self.assertEqual(batch['deferred'],[{'symbol':'TESTB','reason':'REQUEST_BUDGET'}])
    def test_rate_limit_stops_provider_and_is_not_retried(self):
        batch=self.run_batch('rate_limit')
        self.assertEqual(batch['external_requests'],1)
        self.assertIn('Yahoo',batch['blocked_providers'])
        batch=self.run_batch('forbidden')
        self.assertEqual(batch['external_requests'],0)
        self.assertEqual(len(self.calls.read_text().splitlines()),1)
    def test_rejected_body_is_preserved_and_not_added_to_history(self):
        batch=self.run_batch('wrong_day')
        self.assertEqual(batch['successes'],0)
        root=self.inputs/'public-missing-prices/quote-deltas/2026-12-23'
        self.assertEqual(len(list(root.glob('*.rejected.json'))),2)
        self.assertEqual(list(root.glob('*_chart.json')),[])
        batch=self.run_batch('forbidden')
        self.assertEqual(batch['external_requests'],0)
        self.assertEqual(len(self.calls.read_text().splitlines()),2)
    def test_over_eight_missing_members_fails_before_network(self):
        for row in self.rows[:9]:row['指定收盤行情已有保存來源']='否'
        self.write_rows();result=self.run_batch('forbidden',check=False)
        self.assertNotEqual(result.returncode,0);self.assertFalse(self.calls.exists())
    def test_complete_audit_causes_no_queries(self):
        for row in self.rows:row['指定收盤行情已有保存來源']='是'
        self.write_rows();batch=self.run_batch('forbidden')
        self.assertEqual(batch['external_requests'],0);self.assertFalse(self.calls.exists())

if __name__=='__main__':unittest.main()
