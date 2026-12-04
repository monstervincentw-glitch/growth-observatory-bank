"""Loaded by the portfolio process. Surface OAuth failures without logging secrets."""
from urllib.parse import quote

from oauth_messages import oauth_error_code


def _sets_user_cookie(response):
    for key, value in getattr(response, "raw_headers", []) or []:
        if key.lower() != b"set-cookie":
            continue
        text = value.decode("latin1", "ignore")
        name, _, rest = text.partition("=")
        if name.strip() != "_streamlit_user":
            continue
        cookie_value = rest.split(";", 1)[0]
        if cookie_value and "Max-Age=0" not in text:
            return True
    return False


def _install():
    try:
        from streamlit.web.server.starlette import starlette_auth_routes as routes
        from starlette.responses import RedirectResponse
    except Exception:
        return
    if getattr(routes, "_portfolio_oauth_hook", False):
        return
    routes._portfolio_oauth_hook = True
    original = routes._auth_callback

    def fail(raw, showcase=False):
        code = quote(oauth_error_code(raw))
        print('{"oauth_error":"' + code + '"}', flush=True)
        target = "/showcase?login_error=" if showcase else "/?oauth_error="
        return RedirectResponse(target + code, status_code=302, headers={"Cache-Control": "private, no-store"})

    async def wrapped(request, base_url):
        from showcase_web import is_showcase_callback, callback_landing
        showcase = is_showcase_callback(request)
        # Capture before Authlib consumes the state. Cookie presence alone does
        # not mean that the state for this particular login is available.
        provider = routes._get_provider_by_state(request, request.query_params.get("state"))
        provider_error = request.query_params.get("error")
        if provider_error:
            return fail(provider_error, showcase)
        response = await original(request, base_url)
        if not request.query_params.get("code"):
            return response
        if _sets_user_cookie(response):
            if showcase:
                print('{"showcase_auth":"cookie_issued","stage":"callback"}', flush=True)
                return callback_landing(response)
            return response
        return fail("token_exchange" if provider else "state_mismatch", showcase)

    routes._auth_callback = wrapped


_install()

# Only this new signed route is extended. Existing Google owner guard remains.
try:
    from showcase_api import install as install_showcase
    install_showcase()
except Exception:
    # A missing optional projection must not affect the private owner UI.
    pass
