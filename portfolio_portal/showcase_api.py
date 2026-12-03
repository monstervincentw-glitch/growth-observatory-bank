"""Signed, bounded, read-only projection endpoint. No credentials leave origin."""
import base64
import json
import os
import re
import threading
import time

PATH = "/showcase/v1/performance"
# Public verification key is installed for this single owner-private Site.
PUBLIC_KEY = "GkzuhWRRz//Af1g4kLaTUs3jvO/DBswtaenbHAx74dA="
_nonce_lock = threading.Lock()
_cache_lock = threading.Lock()
_seen = {}
_cache = None
_cache_at = 0


def verify(headers, now=None):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    now = time.time() if now is None else now
    stamp, nonce, signature = (headers.get(k, "") for k in ("x-showcase-time", "x-showcase-nonce", "x-showcase-signature"))
    if not re.fullmatch(r"[0-9]{10}", stamp) or abs(now-int(stamp)) > 120 or not re.fullmatch(r"[a-f0-9]{32}", nonce):
        return False
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY, validate=True))
        key.verify(base64.b64decode(signature, validate=True), f"GET\n{PATH}\n{stamp}\n{nonce}".encode())
    except Exception:
        return False
    with _nonce_lock:
        for old in [n for n, t in _seen.items() if now-t > 240]:
            del _seen[old]
        if nonce in _seen or len(_seen) >= 2000:
            return False
        _seen[nonce] = now
    return True


def read_projection():
    import gspread
    from storage import BANK_RESEARCH_SHEET_ID
    from private_publication import cached_read
    info = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])
    book_id = os.environ["PRIVATE_PORTFOLIO_SHEET_ID"]
    if not book_id or book_id == BANK_RESEARCH_SHEET_ID:
        raise ValueError("Invalid private source")
    client = gspread.service_account_from_dict(info, scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    # The collector precomputes an allowlisted anonymous result. No ledger,
    # research pool, prices or filings are fetched by this view.
    result = cached_read(client.open_by_key(book_id)).get("showcase")
    if not isinstance(result, dict):
        raise ValueError("Saved showcase unavailable")
    return result


class RefreshCooldown(Exception):
    def __init__(self, seconds):
        self.seconds = seconds


def cached_projection(force=False):
    global _cache, _cache_at
    with _cache_lock:
        if force:
            from manual_refresh import claim
            wait = claim("showcase")
            if wait:
                raise RefreshCooldown(wait)
        if not force and _cache is not None and time.monotonic()-_cache_at < 120:
            return _cache
        result = read_projection()
        _cache, _cache_at = result, time.monotonic()
        return result


async def endpoint(request):
    from starlette.responses import JSONResponse
    from starlette.concurrency import run_in_threadpool
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    if request.method != "GET" or request.query_params:
        return JSONResponse({"error": "invalid_request"}, status_code=405, headers=headers)
    if not verify(request.headers):
        return JSONResponse({"error": "unauthorized"}, status_code=401, headers=headers)
    try:
        result = await run_in_threadpool(cached_projection)
        return JSONResponse(result, headers=headers)
    except Exception:
        return JSONResponse({"error": "source_unavailable"}, status_code=503, headers=headers)


def install():
    from streamlit.web.server.starlette import starlette_app
    from starlette.routing import Route
    original = starlette_app.create_streamlit_routes
    if getattr(original, "_showcase_installed", False):
        return

    def routes(runtime):
        from showcase_web import routes as web_routes
        return [*web_routes(), Route(PATH, endpoint, methods=["GET", "POST", "PUT", "PATCH", "DELETE"]), *original(runtime)]
    routes._showcase_installed = True
    starlette_app.create_streamlit_routes = routes
