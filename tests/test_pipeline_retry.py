import sys
from pathlib import Path
from copy import deepcopy
from unittest.mock import Mock, patch
import pytest
import requests

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'portfolio_portal'))
from pipeline_worker import merge_runtime,pack,unpack
from request_guard import RequestGuard,Deferred

def test_partial_retry_roundtrip_keeps_each_successful_financial_version_and_price():
    state={'bars':{'GOOD':[{'close':10}],'BAD':[{'close':20}]},
           'financialVersions':{'GOOD':{'token':'g1'},'BAD':{'token':'b1'}},
           'attempts':2,'nextRetry':500,'completedDay':'2026-12-02'}
    merge_runtime(state,{'bars':{'GOOD':[{'close':11}]},'financialVersions':{'GOOD':{'token':'g2'}},'completedDay':'2026-12-02'})
    restored=unpack(pack({'TW':state}))['TW']
    assert restored['financialVersions']=={'GOOD':{'token':'g2'},'BAD':{'token':'b1'}}
    assert restored['bars']['BAD']==[{'close':20}]
    assert restored['bars']['GOOD']==[{'close':11}]
    assert restored['attempts']==2 and restored['nextRetry']==500
    assert restored['completedDay']=='2026-12-02'
    merge_runtime(restored,{'bars':{},'financialVersions':{}})
    assert restored['financialVersions']==state['financialVersions']

@pytest.mark.parametrize('status,body',[(402,b'{}'),(200,b'{"status":402,"msg":"quota"}')])
def test_http_and_body_quota_stop_other_symbols_after_persisted_restart(status,body):
    response=requests.Response();response.status_code=status;response._content=body
    response.headers['Retry-After']='7200'
    session=Mock();session.get.return_value=response;state={}
    with patch('source_cache.read',return_value=None),patch('source_cache.cooldown',return_value=0),patch('source_cache.block'):
        first=RequestGuard(state,lambda:100)
        with pytest.raises(requests.HTTPError):
            first.call('TW:financial:A:v1',lambda:first.network(session,'https://api.finmindtrade.com/api/v4/data?data_id=A'))
        restored=deepcopy(state);second=RequestGuard(restored,lambda:101)
        with pytest.raises(Deferred):
            second.network(session,'https://api.finmindtrade.com/api/v4/data?data_id=B')
        assert session.get.call_count==1
        assert restored['providerCooldowns']['api.finmindtrade.com']==7300
        assert restored['requests']['TW:financial:A:v1']['nextRetry']>=7300
        assert not restored['requests']['TW:financial:A:v1'].get('complete')

def test_three_attempt_limit_survives_restart_and_successful_other_key_is_reused():
    state={'requests':{'bad':{'attempts':3,'nextRetry':0},'good':{'complete':True,'value':123}}}
    fetch=Mock()
    guard=RequestGuard(deepcopy(state),lambda:999999)
    with pytest.raises(Deferred):guard.call('bad',fetch)
    assert guard.call('good',fetch)==123
    fetch.assert_not_called()

def test_all_failed_attempt_saves_progress_without_replacing_bank_snapshot():
    import json
    import pipeline_worker as worker
    state={'bars':{'A':[{'close':10}]},'financialVersions':{'A':{'token':'old'}},
           'attemptDay':'2026-12-02','attempts':1,'nextRetry':0}
    snapshot={'markets':{'US':{'stocks':[],'macro':{'marketAsOf':'2026-12-01','marketComplete':True}},
                        'TW':{'stocks':[],'macro':{'marketAsOf':'2026-12-01','marketComplete':True}}}}
    entry={'snapshot':snapshot,'batch':'retained-success','checksum':'retained-checksum'}
    batch={'day':'2026-12-02','quotes':{'A':{}},'expected':1}
    coverage={'updated':0,'retained':1,'expected':1,'lastCompleteDate':'2026-12-01'}
    outcome={'noProgress':True,'coverage':coverage,'runtime':{'bars':{},'financialVersions':{}}}
    book=Mock();book.values_get.side_effect=[{'values':[]},{'values':[['header'],['TW','','','','','','','',json.dumps(batch)]]},
        {'values':[]},{'values':pack({'TW':state})},{'values':[]}]
    client=Mock();client.open_by_key.return_value=book
    def calculate(args,**kwargs):
        Path(args[-1]).write_text(json.dumps(outcome));return Mock(returncode=0)
    with patch('research.decode_envelope',return_value=entry),patch('pool_check.audit',return_value=None),patch('shared.qqq_pool.audit_qqq',return_value=None), \
         patch('taiwan_capture.recover_quotes',return_value=None),patch.object(worker,'tab'), \
         patch.object(worker,'include_partial_batches',side_effect=lambda _b,q:q), \
         patch.object(worker,'latest_finance',return_value={}),patch.object(worker.subprocess,'run',side_effect=calculate), \
         patch.object(worker,'write_rows') as write:
        assert worker.run_cycle(client,'node',{'TW':{}}) is False
    assert not any(c.args[1]=='bank_snapshot!A1:E300' for c in write.call_args_list)
    status=[c.args[2] for c in write.call_args_list if c.args[1].startswith('pipeline_status!')][-1][0]
    assert status[2:4]==['PARTIAL','retained_no_progress']
    assert status[4]==0 and status[12]=='retained-success'
    saved=[c.args[2] for c in write.call_args_list if c.args[1]=='pipeline_runtime!A1:E500'][-1]
    assert unpack(saved)['TW']['financialVersions']==state['financialVersions']
