"""Server-side PIN gate scoped only to the anonymous showcase."""
import hashlib
import hmac
import math
import os
import re
import secrets
import threading
import time
from itsdangerous import BadSignature, URLSafeTimedSerializer

COOKIE = "__Secure-showcase_session"
COOKIE_PATH = "/showcase"
SESSION_MAX_AGE = 30 * 60
MAX_FAILURES = 5
LOCK_SECONDS = 15 * 60
PIN_PATTERN = re.compile(r"[0-9]{6}\Z")


def make_verifier(pin):
    if not isinstance(pin, str) or not PIN_PATTERN.fullmatch(pin):
        raise ValueError("PIN must contain exactly six ASCII digits")
    salt = secrets.token_hex(16)
    iterations = 300_000
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), iterations).hex()
    return f"pbkdf2_sha256${iterations}${salt}${digest}"


def configuration():
    verifier = os.environ.get("SHOWCASE_PIN_HASH", "").strip()
    secret = os.environ.get("STREAMLIT_COOKIE_SECRET", "").strip()
    try:
        algorithm, count, salt, digest = verifier.split("$")
        iterations = int(count)
        if (algorithm != "pbkdf2_sha256" or not 100_000 <= iterations <= 1_000_000
                or len(bytes.fromhex(salt)) != 16 or len(bytes.fromhex(digest)) != 32 or not secret):
            return None
    except (ValueError, TypeError):
        return None
    return verifier, secret, iterations, salt, digest


def matches(pin, config):
    if not isinstance(pin, str) or not PIN_PATTERN.fullmatch(pin):
        return False
    _, _, count, salt, expected = config
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), count).hex()
    return hmac.compare_digest(digest, expected)


def serializer(config):
    return URLSafeTimedSerializer(config[1], salt="showcase-pin-session-v1")


def session_tag(config):
    # Do not expose a hash of the low-entropy PIN in the browser's signed data.
    return hmac.new(config[1].encode(), config[0].encode(), hashlib.sha256).hexdigest()


def authorized(request):
    config = configuration()
    if config is None:
        return False
    try:
        payload = serializer(config).loads(request.cookies.get(COOKIE, ""), max_age=SESSION_MAX_AGE)
        return (isinstance(payload, dict) and payload.get("purpose") == "showcase"
                and isinstance(payload.get("tag"), str)
                and hmac.compare_digest(payload["tag"], session_tag(config)))
    except (BadSignature, TypeError, ValueError):
        return False


def grant(response):
    config = configuration()
    if config is None:
        raise ValueError("Showcase login unavailable")
    value = serializer(config).dumps({"purpose": "showcase", "tag": session_tag(config)})
    response.set_cookie(COOKIE, value, max_age=SESSION_MAX_AGE, secure=True,
                        httponly=True, samesite="lax", path=COOKIE_PATH)
    return response


def clear(response):
    response.delete_cookie(COOKIE, path=COOKIE_PATH, secure=True, httponly=True, samesite="lax")
    return response


class AttemptLimiter:
    """Atomic shared limit for this single-process Render service, like FCN."""
    def __init__(self, clock=None):
        self.clock = clock or time.monotonic
        self.lock = threading.Lock()
        self.failures = 0
        self.locked_until = 0

    def check(self, candidate, config):
        with self.lock:
            wait = max(0, math.ceil(self.locked_until - self.clock()))
            if wait:
                return False, wait
            success = matches(candidate, config)
            if success:
                self.failures = 0
            else:
                self.failures += 1
                if self.failures >= MAX_FAILURES:
                    self.failures = 0
                    self.locked_until = self.clock() + LOCK_SECONDS
                    return False, LOCK_SECONDS
            return success, 0


limiter = AttemptLimiter()
