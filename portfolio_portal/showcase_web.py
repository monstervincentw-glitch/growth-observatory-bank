"""Google-owner-only presentation routes on the existing Render origin."""
import json
import os
import secrets
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from itsdangerous import URLSafeTimedSerializer, BadSignature
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Route
from starlette.concurrency import run_in_threadpool
from core import owner_allowed

COOKIE = "showcase_return"
RETURN_MAX_AGE = 15 * 60
STATE_PREFIX = "showcase_"
AUTH_MESSAGES = {
    "missing_cookie": "Google 驗證已返回，但這個瀏覽器沒有帶回展示室的登入紀錄。請從下方重新登入，完成手機驗證後回到原來的瀏覽器分頁繼續。",
    "invalid_cookie": "展示室的登入紀錄已失效，請重新登入。",
    "not_logged_in": "Google 登入尚未完成，請重新登入。",
    "origin_mismatch": "登入返回的網站位址不一致，請重新登入；若仍出現此訊息，需要修正網站設定。",
    "unverified_email": "Google 沒有回傳已驗證的電子郵件，請重新選擇帳號登入。",
    "account_not_allowed": "這次登入的 Google 帳號沒有展示室權限。請點下方按鈕，選擇你原本使用的 Google 帳號。無須更改 iPad 或瀏覽器的預設帳號。",
    "state_mismatch": "這次登入的驗證狀態已失效或沒有跟著返回。請重新登入，並在完成手機驗證後回到發起登入的同一個瀏覽器分頁。",
    "token_exchange": "Google 已返回網站，但網站未能完成登入驗證。請重試；若仍失敗，需要檢查網站登入服務。",
    "access_denied": "這次 Google 登入未獲授權或已取消，請重新登入。",
    "login_failed": "網站未能完成 Google 登入，請重新登入。",
}
HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
           "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow",
           "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'self'"}


def origin():
    p = urlsplit(os.environ.get("PORTFOLIO_PUBLIC_URL", "https://growth-portfolio-private-v1.onrender.com"))
    return f"{p.scheme}://{p.netloc}"


def auth_status(request):
    # Use Streamlit's own chunk handling, signature and cookie expiry checks.
    from streamlit.web.server.starlette import starlette_auth_routes as auth
    try:
        raw = auth._get_cookie_value_from_request(request, auth.USER_COOKIE_NAME)
        if not raw:
            return "invalid_cookie" if request.cookies.get(auth.USER_COOKIE_NAME) else "missing_cookie"
        info = json.loads(raw)
        if not isinstance(info, dict):
            return "invalid_cookie"
        if info.get("is_logged_in") is not True:
            return "not_logged_in"
        if info.get("origin") != origin():
            return "origin_mismatch"
        if not owner_allowed(info.get("email"), info.get("email_verified"), info.get("email")):
            return "unverified_email"
        if not owner_allowed(info.get("email"), info.get("email_verified"), os.environ.get("PORTFOLIO_OWNER_EMAIL", "")):
            return "account_not_allowed"
        return "ok"
    except (ValueError, TypeError, KeyError):
        return "invalid_cookie"


def owner(request):
    return auth_status(request) == "ok"


def serializer():
    secret = os.environ.get("STREAMLIT_COOKIE_SECRET")
    if not secret:
        raise ValueError("Missing authentication configuration")
    return URLSafeTimedSerializer(secret, salt="showcase-return-v1")


def returning(request):
    try:
        return serializer().loads(request.cookies.get(COOKIE, ""), max_age=RETURN_MAX_AGE) == "showcase"
    except (BadSignature, ValueError):
        return False


def is_showcase_callback(request):
    # The prefix only selects a fixed return page. Authlib must still validate
    # the full random state, PKCE and nonce before issuing an identity cookie.
    return returning(request) or request.query_params.get("state", "").startswith(STATE_PREFIX)


def login_page(error=None):
    message = AUTH_MESSAGES.get(error, "請選擇你自己的 Google 帳號登入，即可查看匿名投資組合績效。使用家人的裝置也不需要變更裝置或瀏覽器的預設帳號。")
    label = "重新登入／使用其他帳號" if error else "使用 Google 帳號登入"
    code = f'<p style="color:#708194;font-size:12px">登入狀態：{escape(error)}</p>' if error else ""
    return HTMLResponse(f'''<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>投資績效展示室</title><body style="margin:0;background:#f3f6fa;color:#172d43;font:16px system-ui"><main style="max-width:440px;margin:15vh auto;padding:36px;background:white;border:1px solid #e2e8ef;border-radius:12px"><p style="color:#b58a47;font-size:13px;letter-spacing:.12em">PORTFOLIO INSIGHTS</p><h1 style="font-size:25px">投資績效展示室</h1><p role="status" style="color:#708194;line-height:1.8">{escape(message)}</p>{code}<a href="/showcase/login" style="display:block;text-align:center;margin-top:26px;padding:13px;background:#172d43;color:white;border-radius:7px;text-decoration:none">{label}</a></main></body></html>''', status_code=401 if error else 200, headers=HEADERS)


def callback_landing(response):
    # Commit the identity cookie on a first-party HTML response before opening
    # the display. Keep every auth cookie/chunk, never expose them in the HTML.
    landing = HTMLResponse('''<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>登入驗證完成</title><body><p>登入驗證完成，正在開啟投資展示室…</p><a href="/showcase/auth-complete">繼續開啟展示室</a><script>window.location.replace('/showcase/auth-complete');</script></body></html>''', headers=HEADERS)
    landing.raw_headers.extend((key, value) for key, value in response.raw_headers if key.lower() == b"set-cookie")
    return landing


async def complete(request):
    status = auth_status(request)
    # Only a bounded reason, never email, tokens, cookies or request URLs.
    print(json.dumps({"showcase_auth": status, "stage": "complete"}), flush=True)
    response = RedirectResponse("/showcase", status_code=303, headers=HEADERS) if status == "ok" else login_page(status)
    response.delete_cookie(COOKIE, path="/")
    return response


async def page(request):
    status = auth_status(request)
    if status != "ok":
        error = request.query_params.get("login_error")
        if error:
            return login_page(error if error in AUTH_MESSAGES else "login_failed")
        return login_page(None if status == "missing_cookie" else status)
    return HTMLResponse(Path(__file__).with_name("showcase.html").read_text(), headers=HEADERS)


async def login(request):
    if owner(request):
        return RedirectResponse("/showcase", status_code=303, headers=HEADERS)
    from streamlit.web.server.starlette import starlette_auth_routes as auth
    try:
        client, redirect_uri = auth._create_oauth_client("default")
        response = await client.authorize_redirect(request, redirect_uri,
                                                   prompt="select_account",
                                                   state=STATE_PREFIX + secrets.token_urlsafe(32))
    except Exception:
        print('{"showcase_auth":"login_failed","stage":"start"}', flush=True)
        return login_page("login_failed")
    auth._clear_auth_cookie(response, request)
    response.headers.update(HEADERS)
    response.set_cookie(COOKIE, serializer().dumps("showcase"), max_age=RETURN_MAX_AGE, secure=True, httponly=True, samesite="lax", path="/")
    return response


async def performance(request):
    if not owner(request):
        return JSONResponse({"error": "owner_required"}, status_code=401, headers=HEADERS)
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
        return JSONResponse(result, headers=HEADERS)
    except RefreshCooldown as error:
        return JSONResponse({"error": "refresh_cooldown", "retryAfter": error.seconds},
                            status_code=429, headers={**HEADERS, "Retry-After": str(error.seconds)})
    except Exception:
        return JSONResponse({"error": "source_unavailable"}, status_code=503, headers=HEADERS)


async def logout(request):
    from streamlit.web.server.starlette import starlette_auth_routes as auth
    response = RedirectResponse("/showcase", status_code=303, headers=HEADERS)
    auth._clear_auth_cookie(response, request)
    response.delete_cookie(COOKIE, path="/")
    return response


def routes():
    return [Route("/showcase", page), Route("/showcase/", page),
            Route("/showcase/login", login), Route("/showcase/logout", logout),
            Route("/showcase/auth-complete", complete),
            Route("/showcase/performance", performance, methods=["GET", "POST", "PUT", "DELETE", "PATCH"])]
