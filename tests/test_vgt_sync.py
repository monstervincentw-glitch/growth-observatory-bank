from pathlib import Path
import sys
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'portfolio_portal'))
from vgt_sync import sync,BOOK

def test_publication_lag_does_not_replace_existing_sheet_mirrors():
    client=Mock()
    assert sync(client,'2026-12-02',lambda _: {'batch':'etf-0123456789abcdef','through':'2026-12-01'})['status']=='WAITING_FOR_PERFORMANCE'
    client.open_by_key.assert_not_called()

def test_new_verified_batch_updates_all_three_tabs_once_and_repeated_read_is_noop():
    client=Mock();book=client.open_by_key.return_value;book.values_get.return_value={'values':[['old formula']]}
    manifest={'batch':'etf-0123456789abcdef','through':'2026-12-02'}
    assert sync(client,'2026-12-02',lambda _:manifest)['status']=='COMPLETE'
    client.open_by_key.assert_called_with(BOOK)
    data=book.values_batch_update.call_args.args[0]['data']
    assert len(data)==3 and all('?batch=etf-0123456789abcdef' in row['values'][0][0] for row in data)
    book.values_batch_update.reset_mock();book.values_get.return_value={'values':data[0]['values']}
    sync(client,'2026-12-02',lambda _:manifest)
    book.values_batch_update.assert_not_called()

def test_worker_consumes_monitor_market_dates_and_syncs_after_monitor():
    import json,types
    from unittest.mock import patch
    import pipeline_worker
    client=Mock();monitored={'status':'COMPLETE','added':0,'market_dates':{'US':'2026-12-02','TW':'2026-12-02'}}
    fake_storage=types.SimpleNamespace(sheets_client=lambda _:client)
    fake_monitor=types.SimpleNamespace(run=lambda:monitored)
    with patch.dict(sys.modules,{'storage':fake_storage,'monitor_job':fake_monitor}), \
         patch.dict('os.environ',{'GOOGLE_SERVICE_ACCOUNT_JSON':'{}'}), \
         patch.object(pipeline_worker,'run_cycle',return_value=True), \
         patch('vgt_sync.sync',return_value={'status':'COMPLETE'}) as mirror:
        pipeline_worker.run_once()
        mirror.assert_called_once_with(client,'2026-12-02',pipeline_worker.get_json)
