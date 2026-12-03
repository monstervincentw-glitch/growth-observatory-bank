from pathlib import Path
import sys
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'portfolio_portal'))
from request_guard import RequestGuard,Deferred
from private_publication import encode,decode,collector_lock

def test_successful_key_is_not_refetched_after_restart():
    state={};fetch=Mock(return_value={'close':10})
    assert RequestGuard(state,lambda:0).call('US:A:2026-12-02',fetch)=={'close':10}
    RequestGuard(state,lambda:9999).call('US:A:2026-12-02',fetch)
    fetch.assert_called_once();assert state['metrics']['cacheHits']==1

def test_retry_after_limits_calls_and_restarts_do_not_reset_attempts():
    import requests
    response=Mock(status_code=429,headers={'Retry-After':'3600'})
    fail=Mock(side_effect=requests.HTTPError(response=response));state={}
    try:RequestGuard(state,lambda:100).call('key',fail)
    except requests.HTTPError:pass
    assert state['requests']['key']['nextRetry']==3700
    try:RequestGuard(state,lambda:1000).call('key',fail)
    except Deferred:pass
    assert fail.call_count==1
    assert state['metrics']['rateLimited']==1

def test_private_checksum_and_lock_reject_duplicate_work(tmp_path):
    data={'schema':1,'private':{'holdings':['synthetic']}}
    rows=encode(data);assert decode(rows)==data
    path=str(tmp_path/'lock')
    with collector_lock(path) as a:
        with collector_lock(path) as b:assert a and not b
    rows[1][3]='wrong'
    try:decode(rows)
    except ValueError:pass
    else:raise AssertionError('checksum accepted')

def test_python_public_input_is_reused_by_node_without_network(tmp_path,monkeypatch):
    import os,json,subprocess,uuid
    from pathlib import Path
    import source_cache
    scope='test-'+uuid.uuid4().hex;monkeypatch.setenv('PUBLIC_INPUT_CACHE_SCOPE',scope)
    url='https://data.sec.gov/submissions/CIK0000000001.json'
    source_cache.save(url,{'public':'same-response'})
    module=(Path(__file__).resolve().parents[1]/'engine/source-cache.mjs').as_uri()
    js=f"import {{installSourceCache}} from {json.dumps(module)};globalThis.fetch=()=>{{throw Error('duplicate source request')}};const m=installSourceCache();const r=await fetch({json.dumps(url)});process.stdout.write(JSON.stringify({{body:await r.json(),metrics:m}}));"
    result=subprocess.run(['node','--input-type=module','-e',js],capture_output=True,text=True,check=True)
    out=json.loads(result.stdout)
    assert out['body']=={'public':'same-response'}
    assert out['metrics']['networkRequests']==0 and out['metrics']['cacheHits']==1
