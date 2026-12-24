"""Verify that successful roster checks cannot release incomplete performance."""
from pathlib import Path
import json
import sys

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parents[1]/'performance'))
from qqq_universe_history import require_historical_membership

def run():
    output=ROOT/'results'
    candidate=json.loads((output/'candidate-membership-intervals.json').read_text())
    try:
        require_historical_membership(candidate,['2006-01-03'],
            decision_times={'2006-01-03':'2006-01-03T16:00:00-05:00'})
    except ValueError as error:
        rejection=str(error)
    else:
        raise AssertionError('Unverified NDX candidate passed the QQQ history gate')
    check=json.loads((output/'preflight-run.json').read_text())
    assert check['membership_errors']==[]
    assert check['official_event_checks_passed']==check['official_event_checks_total']==7
    assert check['current_qqq_comparison']['candidate_only']==[]
    assert check['current_qqq_comparison']['qqq_only']==[]
    assert check['status']=='BLOCKED_INPUT_GAPS' and check['performance_emitted'] is False
    assert check['symbols_without_any_price_file']>0
    # ON is a real symbol, not a YAML 1.1 Boolean.
    members={s for i in candidate['intervals'] for s in i['symbols']}
    assert 'ON' in members and all(isinstance(s,str) for s in members)
    result={'status':'PASS','checks':7,'candidate_rejected':True,
            'rejection':rejection,'performance_released':False}
    (output/'research-gate-check.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':run()
