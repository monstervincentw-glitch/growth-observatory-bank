"""Exercise the real Streamlit callback and cookie round trip with a fake IdP."""
import importlib.util
import json
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import RedirectResponse
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'portfolio_portal'))
from streamlit.web.server.starlette import starlette_auth_routes as auth
import showcase_web as web


class Provider:
    def __init__(self, email='owner@example.com'):
        self.email = email
        self.calls = []

    async def authorize_redirect(self, request, redirect_uri, **params):
        self.calls.append(params)
        state = params['state']
        request.session['_state_default_' + state] = {'data': {'redirect_uri': redirect_uri}, 'exp': time.time()+3600}
        return RedirectResponse('https://accounts.google.com/authorize?state=' + state)

    async def authorize_access_token(self, request):
        state = request.query_params['state']
        if not request.session.pop('_state_default_' + state, None):
            raise ValueError('Invalid test state')
        return {'userinfo': {'email': self.email, 'email_verified': True}, 'id_token': 'test-id-token', 'access_token': 'test-access-token'}


def wrapped_callback():
    spec = importlib.util.spec_from_file_location('test_showcase_sitecustomize', ROOT/'portfolio_portal/sitecustomize.py')
    module = importlib.util.module_from_spec(spec)
    with patch.object(auth, '_portfolio_oauth_hook', False, create=True), patch('showcase_api.install'):
        original = auth._auth_callback
        try:
            spec.loader.exec_module(module)
            return auth._auth_callback
        finally:
            auth._auth_callback = original


def make_client(provider):
    callback = wrapped_callback()
    from starlette.routing import Route
    async def oauth(request):
        return await callback(request, '')
    app = Starlette(routes=[*web.routes(), Route('/oauth2callback', oauth)], middleware=[Middleware(SessionMiddleware, secret_key='test-only-secret', session_cookie='_streamlit_session', same_site='lax')])
    return TestClient(app, base_url='https://private.test')


import pytest

@pytest.fixture
def configured():
    with patch.dict(os.environ, {'STREAMLIT_COOKIE_SECRET':'test-only-secret', 'PORTFOLIO_OWNER_EMAIL':'owner@example.com', 'PORTFOLIO_PUBLIC_URL':'https://private.test'}), patch.object(auth, 'get_cookie_secret', return_value='test-only-secret'), patch.object(auth, '_get_origin_from_secrets', return_value='https://private.test'):
        yield


def start(client):
    response = client.get('/showcase/login', follow_redirects=False)
    assert response.status_code in (302, 303, 307)
    return response.headers['location'].split('state=')[1]


def test_new_device_login_reaches_display_without_changing_browser_account(configured):
    provider = Provider()
    with patch.object(auth, '_create_oauth_client', return_value=(provider,'https://private.test/oauth2callback')):
        client = make_client(provider)
        state = start(client)
        assert provider.calls[0]['prompt'] == 'select_account'
        response = client.get('/oauth2callback', params={'code':'fake-code', 'state':state})
        assert response.status_code == 200
        assert '/showcase/auth-complete' in response.text
        assert 'test-id-token' not in response.text
        assert 'owner@example.com' not in response.text
        completed = client.get('/showcase/auth-complete', follow_redirects=False)
        assert completed.status_code == 303
        assert completed.headers['location'] == '/showcase'
        assert '/showcase/performance' in client.get('/showcase').text


def test_missing_return_marker_still_keeps_validated_showcase_login_out_of_admin(configured):
    provider = Provider()
    with patch.object(auth, '_create_oauth_client', return_value=(provider,'https://private.test/oauth2callback')):
        client = make_client(provider)
        state = start(client)
        client.cookies.delete(web.COOKIE)
        response = client.get('/oauth2callback', params={'code':'fake-code', 'state':state})
        assert '/showcase/auth-complete' in response.text
        assert client.get('/showcase/auth-complete', follow_redirects=False).headers['location'] == '/showcase'


def test_family_google_account_shows_permission_reason_instead_of_silent_loop(configured):
    provider = Provider('family@example.com')
    with patch.object(auth, '_create_oauth_client', return_value=(provider,'https://private.test/oauth2callback')):
        client = make_client(provider)
        state = start(client)
        client.get('/oauth2callback', params={'code':'fake-code', 'state':state})
        response = client.get('/showcase/auth-complete')
        assert response.status_code == 401
        assert 'account_not_allowed' in response.text
        assert '重新登入／使用其他帳號' in response.text
        assert 'family@example.com' not in response.text
        assert client.post('/showcase/performance', json={}).status_code == 401


def test_lost_browser_identity_cookie_has_clear_reason_and_no_auto_login_loop(configured):
    client = make_client(Provider())
    response = client.get('/showcase/auth-complete')
    assert response.status_code == 401
    assert 'missing_cookie' in response.text
    assert 'location.replace' not in response.text


def test_state_hint_cannot_authenticate_without_original_session(configured):
    client = make_client(Provider())
    response = client.get('/oauth2callback', params={'code':'fake-code', 'state':web.STATE_PREFIX+'invented'})
    assert response.status_code == 401
    assert 'state_mismatch' in response.text
    assert auth.USER_COOKIE_NAME not in client.cookies
    assert client.post('/showcase/performance', json={}).status_code == 401


def test_callback_landing_preserves_each_cookie_chunk(configured):
    response = RedirectResponse('/')
    for name in ['_streamlit_user', '_streamlit_user_1', '_streamlit_user_tokens']:
        response.set_cookie(name, 'signed-test-value', httponly=True)
    landing = web.callback_landing(response)
    assert landing.headers.getlist('set-cookie') == response.headers.getlist('set-cookie')
    assert 'signed-test-value' not in landing.body.decode()


def test_return_marker_survives_longer_new_device_verification(configured):
    with patch('time.time', return_value=1_800_000_000):
        marker = web.serializer().dumps('showcase')
    request = type('Request', (), {'cookies':{web.COOKIE:marker}})()
    with patch('time.time', return_value=1_800_000_601):
        assert web.returning(request)
    with patch('time.time', return_value=1_800_000_901):
        assert not web.returning(request)


def test_untrusted_error_message_cannot_inject_html(configured):
    client = make_client(Provider())
    response = client.get('/showcase', params={'login_error':'<script>alert(1)</script>'})
    assert response.status_code == 401
    assert '<script>alert' not in response.text
    assert 'login_failed' in response.text


def test_regular_private_app_callback_keeps_original_destination(configured):
    provider = Provider()
    callback = wrapped_callback()
    from starlette.requests import Request
    state = 'private_app_state'
    request = Request({'type':'http', 'method':'GET', 'path':'/oauth2callback',
                       'query_string':('code=fake-code&state='+state).encode(),
                       'headers':[], 'session':{'_state_default_'+state:{'data':{}, 'exp':time.time()+3600}}})
    import asyncio
    with patch.object(auth, '_create_oauth_client', return_value=(provider,'https://private.test/oauth2callback')):
        response = asyncio.run(callback(request, ''))
    assert response.status_code == 302
    assert response.headers['location'] == '/'
    assert any(h.startswith('_streamlit_user=') for h in response.headers.getlist('set-cookie'))


def test_unrelated_session_cookie_is_not_misreported_as_token_exchange(configured):
    client = make_client(Provider())
    # Even a session cookie does not supply the state for this callback.
    client.cookies.set('_streamlit_session', 'unrelated')
    response = client.get('/oauth2callback', params={'code':'fake-code','state':web.STATE_PREFIX+'missing'})
    assert response.status_code == 401
    assert 'state_mismatch' in response.text
