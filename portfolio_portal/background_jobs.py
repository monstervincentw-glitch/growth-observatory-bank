"""One local clock; no network polling between bounded market jobs."""
from datetime import datetime
import json
from pathlib import Path
import subprocess
import os
import signal
import sys
import time
import tempfile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
# Existing capture times plus the existing final portfolio checks.
TW = ((16, 30), (17, 30), (18, 30), (21, 27), (21, 40))
US = ((6, 17), (6, 40))
RETRIES = (15 * 60, 45 * 60)


def market_slot(clock):
    local = clock.astimezone(ZoneInfo('Asia/Taipei'))
    minute = local.hour * 60 + local.minute
    slots = [(h, m, 'tw') for h, m in TW if local.weekday() < 5]
    slots += [(h, m, 'us') for h, m in US if 1 <= local.weekday() <= 5]
    due = [(h, m, market) for h, m, market in slots if h * 60 + m <= minute < h * 60 + m + 60]
    if not due:
        return None
    h, m, market = max(due)
    return f'{local.date()}-{market}-{h:02}:{m:02}'


class Schedule:
    """Success stops work; failures get at most two delayed retries per job."""
    def __init__(self):
        self.states = {}
        self.startup_done = False

    def due(self, clock, monotonic):
        today = clock.astimezone(ZoneInfo("Asia/Taipei")).date().isoformat()
        self.states = {k: v for k, v in self.states.items() if k == "startup" or k.startswith(today)}
        slot = market_slot(clock)
        if slot:
            # The market job also repairs NAV, so do not queue a second startup scan.
            self.startup_done = True
            self.states.pop("startup", None)
            key, mode = slot, 'pipeline'
        elif not self.startup_done:
            key, mode = 'startup', 'pipeline'
        else:
            key, mode = 'startup', 'pipeline'
            if key not in self.states:
                return None
        state = self.states.get(key, (0, 0, False))
        attempts, retry_at, complete = state
        if complete or attempts >= 3 or monotonic < retry_at:
            return None
        return key, mode

    def finished(self, key, success, monotonic, retry_delay=0):
        attempts = self.states.get(key, (0, 0, False))[0] + 1
        delay = max(RETRIES[min(attempts - 1, len(RETRIES) - 1)], retry_delay)
        self.states[key] = (attempts, monotonic + delay, success)
        if key == 'startup' and success:
            self.startup_done = True


LAST_RETRY_DELAY = 0

def execute(mode):
    global LAST_RETRY_DELAY
    LAST_RETRY_DELAY = 0
    # Imports, calendars, research payloads and Node buffers die with this worker.
    # No worker-specific PYTHONPATH: sitecustomize is only for the web process.
    command = ('from pipeline_worker import run_once; run_once()' if mode == 'pipeline'
               else 'from nav_recovery import run; import json; r=run(); '
                    'print(json.dumps({"nav_recovery":r}),flush=True); '
                    'raise SystemExit(0 if r["status"]!="PENDING_PRICES" else 2)')
    script = ('import sys; sys.path.insert(0,"portfolio_portal")\ntry:\n    ' + command +
              '\nexcept Exception as e:\n    print({"background_error":type(e).__name__},flush=True);sys.exit(2)')
    result_path=Path(tempfile.gettempdir())/'portfolio-job-result.json'
    result_path.unlink(missing_ok=True)
    process = subprocess.Popen([sys.executable, '-c', script], cwd=ROOT, start_new_session=True,
                               env={**os.environ,'PRIVATE_JOB_RESULT_PATH':str(result_path)})
    try:
        success=process.wait(timeout=1100) == 0
        if result_path.exists():
            try:LAST_RETRY_DELAY=max(0,float(json.loads(result_path.read_text()).get('nextRetry',0))-time.time())
            except (ValueError,TypeError,OSError):pass
        return success
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        return False


def loop():
    schedule = Schedule()
    time.sleep(60)  # Let the owner's first page load finish before recovery.
    while True:
        clock = datetime.now(ZoneInfo('Asia/Taipei'))
        job = schedule.due(clock, time.monotonic())
        if job:
            key, mode = job
            success = execute(mode)
            schedule.finished(key, success, time.monotonic(), LAST_RETRY_DELAY)
            print(json.dumps({'background_job': mode, 'slot': key,
                              'status': 'complete' if success else 'retry_bounded'}), flush=True)
        time.sleep(30)  # Local clock only; makes no Sheets or HTTP requests.
