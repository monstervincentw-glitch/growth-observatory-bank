"""Per-process cooldown shared by owner tabs; no network work on rejection."""
import threading
import time

LOCK = threading.Lock()
LAST = {}
COOLDOWN = 60


def claim(scope, now=None):
    now = time.monotonic() if now is None else now
    with LOCK:
        remaining = COOLDOWN - (now - LAST.get(scope, float('-inf')))
        if remaining > 0:
            return max(1, int(remaining + 0.999))
        LAST[scope] = now  # Also bound retries when the subsequent read fails.
        return 0
