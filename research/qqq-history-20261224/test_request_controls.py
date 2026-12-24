"""Offline behavior tests for cache reuse, rate limits and the shared budget."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parent

MOCK='''
import io,json,os
from urllib.error import HTTPError
import urllib.request
def fake(request,timeout=None):
    url=request.full_url
    with open(os.environ['TEST_CALLS'],'a') as stream:stream.write(url+'\\n')
    if os.environ['TEST_MODE']=='forbidden':raise AssertionError('Unexpected request on a cache hit')
    if os.environ['TEST_MODE']=='rate_limit':raise HTTPError(url,429,'rate limit',{},None)
    if 'company_tickers' in url:
        data={'0':{'ticker':'TESTA','cik_str':111,'title':'Issuer A'},'1':{'ticker':'TESTB','cik_str':222,'title':'Issuer B'}}
    elif 'finance/chart/' in url:
        symbol=url.split('/finance/chart/')[1].split('?')[0]
        data={'chart':{'result':[{'meta':{'symbol':symbol},'timestamp':[1700000000]}]}}
    else:data={'facts':{}}
    return io.BytesIO(json.dumps(data).encode())
urllib.request.urlopen=fake
'''

class RequestControls(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
        self.root=self.base/'repo/research/job';self.root.mkdir(parents=True)
        self.out=self.root/'results';self.out.mkdir()
        for name in ('acquire_missing_batch.py','run_acquisition_phase.py'):
            shutil.copy2(ROOT/name,self.root/name)
        docs=self.base/'repo/docs';docs.mkdir()
        (docs/'qqq-holdings-20261222.json').write_text(json.dumps({'holdings':[
            {'ticker':s,'securityTypeCode':'COM'} for s in ('TESTA','TESTB')]}))
        (self.out/'symbol-input-coverage.csv').write_text('symbol,member_sessions,price_file_exists\nTESTA,100,False\nTESTB,99,False\n')
        self.inputs=self.base/'inputs';self.cache=self.inputs/'public-missing-prices';self.cache.mkdir(parents=True)
        self.mapping={'0':{'ticker':'TESTA','cik_str':111,'title':'Issuer A'},
                      '1':{'ticker':'TESTB','cik_str':222,'title':'Issuer B'}}
        (self.out/'request-ledger.json').write_text(json.dumps({'market_data_api_requests':
            {'price':0,'financial':0,'macro':0,'identity':0}}))
        mock=self.base/'mock';mock.mkdir();(mock/'sitecustomize.py').write_text(MOCK)
        self.calls=self.base/'calls.txt'
        self.environment=dict(os.environ,PYTHONPATH=str(mock),TEST_CALLS=str(self.calls))

    def tearDown(self):self.temp.cleanup()

    def run_script(self,name,mode,*args):
        environment=dict(self.environment,TEST_MODE=mode)
        result=subprocess.run([sys.executable,str(self.root/name),str(self.inputs),*args],
                              capture_output=True,text=True,env=environment,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        return json.loads((self.out/'request-ledger.json').read_text())

    def test_existing_files_issue_no_requests(self):
        (self.cache/'sec-company-tickers.json').write_text(json.dumps(self.mapping))
        for symbol in ('TESTA','TESTB'):
            for kind in ('chart','facts'):(self.cache/f'{symbol}_{kind}.json').write_text('{}')
        ledger=self.run_script('acquire_missing_batch.py','forbidden','--limit','2')
        self.assertEqual(sum(ledger['market_data_api_requests'].values()),0)
        self.assertFalse(self.calls.exists())

    def test_rate_limit_stops_and_is_not_retried_next_batch(self):
        (self.cache/'sec-company-tickers.json').write_text(json.dumps(self.mapping))
        self.run_script('acquire_missing_batch.py','rate_limit','--limit','2')
        ledger=self.run_script('acquire_missing_batch.py','forbidden','--limit','2')
        self.assertEqual(sum(ledger['market_data_api_requests'].values()),2)
        self.assertEqual(len(self.calls.read_text().splitlines()),2)
        self.assertEqual(ledger['acquisition_batches'][-1]['symbols'],[])

    def test_phase_budget_includes_identity_lookup(self):
        ledger=self.run_script('run_acquisition_phase.py','success','--max-requests','2','--max-batches','8')
        self.assertEqual(sum(ledger['market_data_api_requests'].values()),2)
        self.assertEqual(len(self.calls.read_text().splitlines()),2)
        phase=json.loads((self.out/'acquisition-phase-02.json').read_text())
        self.assertEqual(phase['stop_reason'],'PHASE_REQUEST_BUDGET')
        self.assertFalse((self.cache/'TESTA_facts.json').exists())

if __name__=='__main__':unittest.main()
