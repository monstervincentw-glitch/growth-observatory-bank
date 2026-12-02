"""Google-owner-only presentation routes on the existing Render origin."""
import json
import os
from pathlib import Path
from urllib.parse import quote, urlsplit

from itsdangerous import URLSafeTimedSerializer, BadSignature
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Route
from starlette.concurrency import run_in_threadpool
from core import owner_allowed

COOKIE = "showcase_return"
HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
           "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow",
           "Content-Security-Policy": "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'self'"}


def origin():
    p = urlsplit(os.environ.get("PORTFOLIO_PUBLIC_URL", "https://growth-portfolio-private-v1.onrender.com"))
    return f"{p.scheme}://{p.netloc}"


def owner(request):
    # Use Streamlit's own chunk handling, signature and cookie expiry checks.
    from streamlit.web.server.starlette import starlette_auth_routes as auth
    try:
        raw = auth._get_cookie_value_from_request(request, auth.USER_COOKIE_NAME)
        info = json.loads(raw) if raw else {}
        return (info.get("is_logged_in") is True and info.get("origin") == origin()
                and owner_allowed(info.get("email"), info.get("email_verified"), os.environ.get("PORTFOLIO_OWNER_EMAIL", "")))
    except (ValueError, TypeError, KeyError):
        return False


def serializer():
    secret = os.environ.get("STREAMLIT_COOKIE_SECRET")
    if not secret:
        raise ValueError("Missing authentication configuration")
    return URLSafeTimedSerializer(secret, salt="showcase-return-v1")


def returning(request):
    try:
        return serializer().loads(request.cookies.get(COOKIE, ""), max_age=300) == "showcase"
    except (BadSignature, ValueError):
        return False


async def page(request):
    if not owner(request):
        return HTMLResponse('''<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>投資績效展示室</title><body style="margin:0;background:#f3f6fa;color:#172d43;font:16px system-ui"><main style="max-width:440px;margin:15vh auto;padding:36px;background:white;border:1px solid #e2e8ef;border-radius:12px"><p style="color:#b58a47;font-size:13px;letter-spacing:.12em">PORTFOLIO INSIGHTS</p><h1 style="font-size:25px">投資績效展示室</h1><p style="color:#708194;line-height:1.8">使用原本的 Google 帳號登入，即可查看匿名投資組合績效。僅限擁有者存取。</p><a href="/showcase/login" style="display:block;text-align:center;margin-top:26px;padding:13px;background:#172d43;color:white;border-radius:7px;text-decoration:none">使用 Google 帳號登入</a></main></body></html>''', headers=HEADERS)
    return HTMLResponse(Path(__file__).with_name("showcase.html").read_text(), headers=HEADERS)


async def login(request):
    if owner(request):
        return RedirectResponse("/showcase", status_code=303, headers=HEADERS)
    from streamlit.auth_util import encode_provider_token
    response = RedirectResponse("/auth/login?provider=" + quote(encode_provider_token("default"), safe=""), status_code=303, headers=HEADERS)
    response.set_cookie(COOKIE, serializer().dumps("showcase"), max_age=300, secure=True, httponly=True, samesite="lax", path="/")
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
            Route("/showcase/performance", performance, methods=["GET", "POST", "PUT", "DELETE", "PATCH"])]
