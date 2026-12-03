from datetime import datetime, timedelta
from pathlib import Path
import sys
from unittest.mock import patch, Mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'portfolio_portal'))
from background_jobs import Schedule, market_slot, execute

def clock(s='2026-12-02T12:00:00+08:00'):
    return datetime.fromisoformat(s)

def test_idle_after_startup_has_no_jobs_even_five_minutes_later():
    state = Schedule()
    assert state.due(clock(), 0) == ('startup', 'pipeline')
    state.finished('startup', True, 0)
    for minute in range(1, 181):
        assert state.due(clock() + timedelta(minutes=minute), minute * 60) is None

def test_failure_retries_only_after_15_then_45_minutes_and_stops():
    state = Schedule()
    state.finished('startup', False, 0)
    assert state.due(clock(), 899) is None
    assert state.due(clock(), 900) == ('startup', 'pipeline')
    state.finished('startup', False, 900)
    assert state.due(clock(), 3599) is None
    assert state.due(clock(), 3600) == ('startup', 'pipeline')
    state.finished('startup', False, 3600)
    assert state.due(clock(), 99999) is None

def test_market_job_replaces_startup_and_once_per_slot():
    state = Schedule()
    t = clock('2026-12-02T16:30:00+08:00')
    key, mode = state.due(t, 0)
    assert mode == 'pipeline'
    state.finished(key, True, 0)
    assert state.due(t + timedelta(minutes=5), 300) is None
    assert state.due(t + timedelta(hours=1), 3600)[1] == 'pipeline'

def test_weekends_and_us_close_days():
    assert market_slot(clock('2026-12-06T16:30:00+08:00')) is None
    assert market_slot(clock('2026-12-07T06:17:00+08:00')) is None
    assert market_slot(clock('2026-12-05T06:17:00+08:00')).endswith('us-06:17')

def test_worker_ends_without_importing_calendars_in_supervisor():
    with patch('background_jobs.subprocess.Popen') as popen:
        popen.return_value.wait.return_value = 0
        assert execute('recover') is True
        assert popen.call_args.kwargs['start_new_session'] is True
        assert 'nav_recovery' in popen.call_args.args[0][-1]

def test_timeout_kills_worker_and_node_process_group():
    import subprocess
    with patch('background_jobs.subprocess.Popen') as popen, patch('background_jobs.os.killpg') as kill:
        popen.return_value.pid = 123
        popen.return_value.wait.side_effect = [subprocess.TimeoutExpired('worker', 1100), 0]
        assert execute('pipeline') is False
        assert kill.call_args.args[0] == 123

def test_provider_retry_after_extends_the_single_scheduler_retry():
    state=Schedule()
    state.finished('startup',False,0,retry_delay=3600)
    assert state.due(clock(),900) is None
    assert state.due(clock(),3599) is None
    assert state.due(clock(),3600)==('startup','pipeline')
