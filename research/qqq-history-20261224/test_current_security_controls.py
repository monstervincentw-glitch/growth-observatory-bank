"""Offline fixtures for identity, security-window and quota controls."""
from pathlib import Path
import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('current_acquire',ROOT/'acquire_current_security_batch.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class CurrentSecurityControls(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
        self.root=self.base/'repo/research/job';self.root.mkdir(parents=True)
        (self.root/'results').mkdir();(self.base/'repo/docs').mkdir()
        shutil.copy2(ROOT/'acquire_current_security_batch.py',self.root)
        self.security={'symbol':'GOOG','facts_cik':123,'current_cusip':'CLASSC',
                       'acquire_from':'2025-02-24'}
        self.manifest={'scope':'CURRENT_SECURITY_INPUT_ACQUISITION_ONLY','through':'2025-02-25',
                       'securities':[self.security]}
        (self.root/'current-security-acquisition.json').write_text(json.dumps(self.manifest))
        (self.base/'repo/docs/qqq-holdings-20261222.json').write_text(json.dumps({'holdings':[
            {'ticker':'GOOG','cusip':'CLASSC'}]}))
        self.inputs=self.base/'inputs';self.cache=self.inputs/'public-missing-prices';self.cache.mkdir(parents=True)
        (self.cache/'sec-company-tickers.json').write_text(json.dumps({'0':{'ticker':'GOOG','cik_str':123}}))
        (self.root/'results/request-ledger.json').write_text(json.dumps({'market_data_api_requests':
            {'price':0,'financial':0,'identity':0,'macro':0}}))
        self.chart={'chart':{'result':[{'meta':{'symbol':'GOOG'},'timestamp':[1740407400],
            'indicators':{'quote':[{'open':[1.0],'close':[1.1]}]}}]}}
        self.mock=self.base/'mock';self.mock.mkdir();self.calls=self.base/'calls.txt'
        (self.mock/'sitecustomize.py').write_text('''
import io,json,os
from urllib.error import HTTPError
import urllib.request
def fake(request,timeout=None):
 with open(os.environ['TEST_CALLS'],'a') as f:f.write(request.full_url+'\\n')
 mode=os.environ['TEST_MODE']
 if mode=='forbidden':raise AssertionError('Unexpected provider request')
 if mode=='rate_limit':raise HTTPError(request.full_url,429,'limit',{},None)
 data=json.loads(os.environ['TEST_CHART']) if 'finance/chart/' in request.full_url else {'cik':123,'facts':{'us-gaap':{}}}
 return io.BytesIO(json.dumps(data).encode())
urllib.request.urlopen=fake
''')
    def tearDown(self):self.temp.cleanup()
    def run_batch(self,mode,budget=5):
        env=dict(os.environ,PYTHONPATH=str(self.mock),TEST_CALLS=str(self.calls),
                 TEST_MODE=mode,TEST_CHART=json.dumps(self.chart))
        result=subprocess.run([sys.executable,str(self.root/'acquire_current_security_batch.py'),
            str(self.inputs),'--max-requests',str(budget)],env=env,capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        return json.loads((self.root/'results/acquisition-phase-03.json').read_text())
    def test_window_rejects_wrong_class_era_and_future(self):
        for stamp in (1396445400,1740666600):
            data=copy.deepcopy(self.chart);data['chart']['result'][0]['timestamp']=[stamp]
            with self.assertRaises(ValueError):module.validate_chart(data,self.security,'2025-02-25')
    def test_identity_rejects_wrong_symbol_and_facts(self):
        data=copy.deepcopy(self.chart);data['chart']['result'][0]['meta']['symbol']='GOOGL'
        with self.assertRaises(ValueError):module.validate_chart(data,self.security,'2025-02-25')
        with self.assertRaises(ValueError):module.validate_facts({'cik':999,'facts':{'us-gaap':{}}},self.security)
    def test_request_budget_is_hard_and_rerun_reuses_cache(self):
        batch=self.run_batch('success',1)
        self.assertEqual(batch['external_requests'],1)
        self.assertFalse((self.cache/'GOOG_facts.json').exists())
        self.assertEqual(len(self.calls.read_text().splitlines()),1)
        (self.cache/'GOOG_facts.json').write_text(json.dumps({'cik':123,'facts':{'us-gaap':{}}}))
        batch=self.run_batch('forbidden')
        self.assertEqual(batch['external_requests'],0)
        self.assertEqual(len(self.calls.read_text().splitlines()),1)
    def test_rate_limit_is_not_retried(self):
        batch=self.run_batch('rate_limit')
        self.assertEqual(batch['external_requests'],2)
        batch=self.run_batch('forbidden')
        self.assertEqual(batch['external_requests'],0)
        self.assertEqual(len(self.calls.read_text().splitlines()),2)
    def test_facts_reuse_requires_same_cik_and_zero_requests(self):
        source=self.inputs/'existing.json';source.write_text(json.dumps({'cik':123,'facts':{'us-gaap':{}}}))
        self.security.update(reuse_facts='existing.json',facts_scope='Consolidated facts only')
        (self.root/'current-security-acquisition.json').write_text(json.dumps(self.manifest))
        (self.cache/'GOOG_chart.json').write_text(json.dumps(self.chart))
        batch=self.run_batch('forbidden')
        self.assertEqual(batch['external_requests'],0)
        self.assertEqual((self.cache/'GOOG_facts.json').read_bytes(),source.read_bytes())
        self.assertFalse(self.calls.exists())

if __name__=='__main__':unittest.main()
