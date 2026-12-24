from pathlib import Path
import sys,json,gzip
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'portfolio_portal'))
import pipeline_worker as worker
from shared.qqq_pool import audit_qqq

def test_onboarding_crash_keeps_roster_and_reserves_unique_requests_before_io():
    root=Path(__file__).resolve().parents[1]
    original=json.loads(gzip.decompress((root/'data/snapshot.json.gz').read_bytes()))
    payload=json.loads((root/'docs/qqq-holdings-20261222.json').read_text())
    snapshot=audit_qqq(original,'2026-12-24T02:00:00+00:00',lambda:payload,lambda:{})
    # Reservation behavior is tested on the first eligible close.
    snapshot["markets"]["US"]["macro"]["marketAsOf"]="2026-12-24"
    entry={'snapshot':snapshot}
    book=Mock();book.values_get.return_value={'values':[]}
    writes=[]
    def saved(_book,rectangle,rows):
        from research import decode_envelope
        checkpoint=decode_envelope(rows[:int(rows[1][2])+1])
        writes.append(checkpoint)
    def fail(*args,**kwargs):
        assert len(writes)==1
        pool=writes[0]['snapshot']['markets']['US']['macro']['researchPool']
        reserved=[m['symbol'] for m in pool['members'] if m.get('lastAttemptDay')==snapshot['markets']['US']['macro']['marketAsOf']]
        assert len(reserved)==8 and 'ANT' in reserved
        raise RuntimeError('simulated worker crash')
    with patch('research.decode_envelope',return_value=entry),patch.object(worker,'write_rows',side_effect=saved),patch.object(worker.subprocess,'run',side_effect=fail):
        worker.refresh_pool_members(book,'node',entry)
    assert len(writes)==1
    assert writes[0]['snapshot']['markets']['US']['stocks']==original['markets']['US']['stocks']
    assert len(writes[0]['snapshot']['markets']['US']['macro']['researchPool']['members'])==63


def test_ineligible_close_never_reserves_budget_or_starts_node():
    root=Path(__file__).resolve().parents[1]
    original=json.loads(gzip.decompress((root/'data/snapshot.json.gz').read_bytes()))
    payload=json.loads((root/'docs/qqq-holdings-20261222.json').read_text())
    snapshot=audit_qqq(original,'2026-12-24T02:00:00Z',lambda:payload,lambda:{})
    snapshot['markets']['US']['macro']['marketAsOf']='2026-12-23'
    book=Mock()
    with patch.object(worker,'write_rows') as writes,patch.object(worker.subprocess,'run') as node:
        worker.refresh_pool_members(book,'node',{'snapshot':snapshot})
    writes.assert_not_called();node.assert_not_called()
