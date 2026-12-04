"""PIN-only anonymous presentation routes on the existing Render origin."""
import json
import os
from html import escape
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from itsdangerous import BadSignature, URLSafeTimedSerializer
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Route
from starlette.concurrency import run_in_threadpool
import showcase_pin as pin

# Retain the old return hint for Google flows already in flight. Google cookies
# never grant access to this PIN-protected showcase.
COOKIE = "showcase_return"
HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
           "Referrer-Policy": "same-origin", "X-Robots-Tag": "noindex, nofollow",
           "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'self'"}


def origin():
    p = urlsplit(os.environ.get("PORTFOLIO_PUBLIC_URL", "https://growth-portfolio-private-v1.onrender.com").strip())
    return f"{p.scheme}://{p.netloc}"


def owner(request):
    # Compatibility name for the presentation gate; authorization is PIN-only.
    return pin.authorized(request)


def returning(request):
    try:
        secret = os.environ.get("STREAMLIT_COOKIE_SECRET", "").strip()
        if not secret:
            return False
        return URLSafeTimedSerializer(secret, salt="showcase-return-v1").loads(request.cookies.get(COOKIE, ""), max_age=900) == "showcase"
    except (BadSignature, ValueError):
        return False


def login_page(message="", status=200, retry_after=None):
    available = pin.configuration() is not None
    if not available:
        message, status = "登入設定尚未完成，請稍後再試。", 503
    notice = f'<p role="alert" class="notice">{escape(message)}</p>' if message else ""
    disabled = " disabled" if not available or retry_after else ""
    html = f'''<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>投資績效展示室</title><style>
*{{box-sizing:border-box}}body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;background:#f3f6fa;color:#172d43;font:16px system-ui,-apple-system,sans-serif}}main{{width:100%;max-width:420px;padding:36px;background:white;border:1px solid #e2e8ef;border-radius:14px;box-shadow:0 15px 50px #172d4308}}.eyebrow{{color:#b58a47;font-size:12px;letter-spacing:.12em}}h1{{font-size:26px;margin:12px 0}}.note{{color:#708194;line-height:1.8;font-size:14px}}label{{display:block;font-size:14px;margin:26px 0 10px}}input{{width:100%;padding:14px;border:1px solid #cbd5df;border-radius:8px;font-size:24px;letter-spacing:.35em;text-align:center;color:#172d43}}input:focus{{outline:2px solid #b58a47;outline-offset:2px}}button{{width:100%;margin-top:20px;padding:14px;background:#172d43;color:white;border:0;border-radius:8px;font:inherit;font-weight:600;cursor:pointer}}button:disabled{{opacity:.5;cursor:default}}.notice{{color:#a04738;font-size:14px;line-height:1.7}}
</style></head><body><main><p class="eyebrow">PORTFOLIO INSIGHTS</p><h1>投資績效展示室</h1><p class="note">輸入六位數密碼，查看投資組合績效。</p>{notice}<form action="/showcase/login" method="post"><label for="pin">六位數密碼</label><input id="pin" name="pin" type="password" inputmode="numeric" pattern="[0-9]{{6}}" minlength="6" maxlength="6" autocomplete="current-password" placeholder="••••••" required{disabled}><button type="submit"{disabled}>登入展示室</button></form></main></body></html>'''
    headers = {**HEADERS, **({"Retry-After": str(retry_after)} if retry_after else {})}
    return HTMLResponse(html, status_code=status, headers=headers)


async def page(request):
    if not pin.authorized(request):
        return login_page()
    response = HTMLResponse(Path(__file__).with_name("showcase.html").read_text(), headers=HEADERS)
    return pin.grant(response)


async def login(request):
    if request.method == "GET":
        return RedirectResponse("/showcase", status_code=303, headers=HEADERS)
    if request.headers.get("origin") != origin():
        return login_page("登入要求無法確認，請從展示室頁面重新登入。", 403)
    config = pin.configuration()
    if config is None:
        return login_page()
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 128:
            return login_page("請輸入六位數字密碼。", 400)
    try:
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
            raise ValueError("Invalid form")
        fields = parse_qs(body.decode("ascii"), keep_blank_values=True, strict_parsing=True)
        if set(fields) != {"pin"} or len(fields["pin"]) != 1:
            raise ValueError("Invalid form")
        candidate = fields["pin"][0]
    except (ValueError, UnicodeError):
        return login_page("請輸入六位數字密碼。", 400)
    success, wait = await run_in_threadpool(pin.limiter.check, candidate, config)
    if wait:
        return login_page(f"輸入錯誤次數過多，請約 {max(1, (wait+59)//60)} 分鐘後再試。", 429, wait)
    if not success:
        return login_page("密碼不正確，請重新輸入。", 401)
    return pin.grant(RedirectResponse("/showcase", status_code=303, headers=HEADERS))


async def performance(request):
    if not pin.authorized(request):
        return JSONResponse({"error": "login_required"}, status_code=401, headers=HEADERS)
    if request.method != "POST":
        return JSONResponse({"error": "method_not_allowed"}, status_code=405, headers=HEADERS)
    if request.headers.get("origin") != origin():
        return JSONResponse({"error": "origin_required"}, status_code=403, headers=HEADERS)
    if request.query_params or len(await request.body()) > 32:
        return JSONResponse({"error": "invalid_request"}, status_code=400, headers=HEADERS)
    try:
        body = json.loads(await request.body() or b"{}")
        if not isinstance(body, dict) or (body and (set(body) != {"refresh"} or body["refresh"] is not True)):
            raise ValueError("Invalid refresh request")
    except (ValueError, TypeError):
        return JSONResponse({"error": "invalid_request"}, status_code=400, headers=HEADERS)
    from showcase_api import cached_projection, RefreshCooldown
    try:
        result = await run_in_threadpool(cached_projection, force=body.get("refresh") is True)
        return pin.grant(JSONResponse(result, headers=HEADERS))
    except RefreshCooldown as error:
        return pin.grant(JSONResponse({"error": "refresh_cooldown", "retryAfter": error.seconds},
                            status_code=429, headers={**HEADERS, "Retry-After": str(error.seconds)}))
    except Exception:
        return pin.grant(JSONResponse({"error": "source_unavailable"}, status_code=503, headers=HEADERS))


async def logout(request):
    response = RedirectResponse("/showcase", status_code=303, headers=HEADERS)
    response.delete_cookie(COOKIE, path="/")
    return pin.clear(response)


def routes():
    return [Route("/showcase", page), Route("/showcase/", page),
            Route("/showcase/login", login, methods=["GET", "POST"]),
            Route("/showcase/logout", logout), Route("/showcase/auth-complete", page),
            Route("/showcase/performance", performance, methods=["GET", "POST", "PUT", "DELETE", "PATCH"])]
