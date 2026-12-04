"""PIN login, anonymous projection gating and isolation from private Google login."""
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient
from starlette.requests import Request
from streamlit.web.server.starlette import starlette_auth_routes as auth

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'portfolio_portal'))
import showcase_pin as pin
import showcase_web as web

TEST_PIN = '120034'
TEST_ORIGIN = 'https://private.test'


@pytest.fixture
def client():
    verifier = pin.make_verifier(TEST_PIN)
    with patch.dict(os.environ, {'SHOWCASE_PIN_HASH':verifier, 'STREAMLIT_COOKIE_SECRET':'test-only-secret', 'PORTFOLIO_PUBLIC_URL':TEST_ORIGIN}), patch.object(pin, 'limiter', pin.AttemptLimiter()):
        yield TestClient(Starlette(routes=web.routes()), base_url=TEST_ORIGIN)


def enter(client, candidate=TEST_PIN, **kwargs):
    return client.post('/showcase/login', data={'pin':candidate}, headers={'origin':TEST_ORIGIN}, follow_redirects=False, **kwargs)


def test_anonymous_login_page_has_only_pin_form_and_no_private_data(client):
    with patch('showcase_api.cached_projection') as read:
        response = client.get('/showcase')
        assert response.status_code == 200
        assert '六位數密碼' in response.text
        assert 'inputmode="numeric"' in response.text
        assert 'type="password"' in response.text
        assert 'Google' not in response.text
        assert TEST_PIN not in response.text
        assert '目前持有標的' not in response.text
        assert client.post('/showcase/performance', json={}).status_code == 401
        read.assert_not_called()


def test_native_form_keeps_same_origin_for_post_without_exposing_cross_origin_referrers(client):
    response = client.get('/showcase')
    # Fetch's append-Origin algorithm serializes the origin as "null" on a
    # native navigation POST under no-referrer. Our same-origin check must
    # receive the real origin from the native form, as it does from fetch().
    assert response.headers['referrer-policy'] == 'same-origin'
    assert 'method="post"' in response.text
    assert 'action="/showcase/login"' in response.text
    assert enter(client).status_code == 303
    client.get('/showcase/logout')
    denied = client.post('/showcase/login',data={'pin':TEST_PIN},headers={'origin':'null'})
    assert denied.status_code == 403


def test_new_device_pin_login_reads_existing_projection_and_cookie_is_scoped(client):
    response = enter(client)
    assert response.status_code == 303
    assert response.headers['location'] == '/showcase'
    cookie = response.headers['set-cookie']
    for flag in ['HttpOnly', 'Secure', 'SameSite=lax', 'Path=/showcase', 'Max-Age=1800']:
        assert flag in cookie
    assert auth.USER_COOKIE_NAME not in response.cookies
    assert '/showcase/performance' in client.get('/showcase').text
    with patch('showcase_api.cached_projection', return_value={'schema':1,'accounts':[]}) as read:
        response = client.post('/showcase/performance', json={}, headers={'origin':TEST_ORIGIN})
        assert response.status_code == 200
        assert response.json() == {'schema':1,'accounts':[]}
        read.assert_called_once_with(force=False)
    assert response.headers['cache-control'] == 'private, no-store'


def test_wrong_pin_never_grants_cookie_or_reads_source(client):
    with patch('showcase_api.cached_projection') as read:
        response = enter(client, '999999')
        assert response.status_code == 401
        assert '密碼不正確' in response.text
        assert '999999' not in response.text
        assert pin.COOKIE not in client.cookies
        assert client.post('/showcase/performance', json={}).status_code == 401
        read.assert_not_called()


@pytest.mark.parametrize('candidate', ['12345','1234567','１２３４５６','123 45','abcdef',''])
def test_only_six_ascii_digits_are_accepted(client, candidate):
    assert enter(client, candidate).status_code == 401
    assert pin.COOKIE not in client.cookies


def test_five_failures_lock_all_attempts_for_fifteen_minutes(client):
    now = [1000.0]
    with patch.object(pin, 'limiter', pin.AttemptLimiter(clock=lambda:now[0])):
        for _ in range(4):
            assert enter(client, '999999').status_code == 401
        response = enter(client, '999999')
        assert response.status_code == 429
        assert response.headers['retry-after'] == '900'
        assert enter(client).status_code == 429
        now[0] += 901
        assert enter(client).status_code == 303


def test_login_and_read_reject_cross_origin_requests(client):
    assert client.post('/showcase/login', data={'pin':TEST_PIN}, headers={'origin':'https://evil.test'}).status_code == 403
    assert client.post('/showcase/login', data={'pin':TEST_PIN}).status_code == 403
    enter(client)
    with patch('showcase_api.cached_projection') as read:
        assert client.post('/showcase/performance', json={}, headers={'origin':'https://evil.test'}).status_code == 403
        read.assert_not_called()
    assert client.get('/showcase/performance').status_code == 405
    assert client.delete('/showcase/performance').status_code == 405


def test_missing_or_invalid_pin_configuration_fails_closed(client):
    for value in ['', 'malformed', 'pbkdf2_sha256$-1$00$00']:
        with patch.dict(os.environ, {'SHOWCASE_PIN_HASH':value}):
            assert client.get('/showcase').status_code == 503
            assert enter(client).status_code == 503
            assert client.post('/showcase/performance', json={}).status_code == 401


def test_cookie_expiry_and_pin_rotation_require_login_again(client):
    with patch('time.time', return_value=1_800_000_000):
        assert enter(client).status_code == 303
    cookie = client.cookies.get(pin.COOKIE)
    request = Request({'type':'http','headers':[(b'cookie', (pin.COOKIE+'='+cookie).encode())]})
    with patch('time.time', return_value=1_800_001_799):
        assert pin.authorized(request)
    with patch('time.time', return_value=1_800_001_801):
        assert not pin.authorized(request)
    with patch.dict(os.environ, {'SHOWCASE_PIN_HASH':pin.make_verifier('654321')}), patch('time.time', return_value=1_800_000_001):
        assert not pin.authorized(request)


def test_tampered_session_cookie_is_rejected(client):
    enter(client)
    client.cookies.clear()
    client.cookies.set(pin.COOKIE, 'tampered')
    assert client.post('/showcase/performance', json={}).status_code == 401
    assert '六位數密碼' in client.get('/showcase').text


def test_pin_cookie_never_authenticates_google_private_app_and_google_cannot_bypass_pin(client):
    google_info = {'email':'owner@example.com','email_verified':True,'is_logged_in':True,'origin':TEST_ORIGIN}
    google_cookie = auth.create_signed_value('test-only-secret', auth.USER_COOKIE_NAME, json.dumps(google_info)).decode()
    client.cookies.set(auth.USER_COOKIE_NAME, google_cookie)
    assert client.post('/showcase/performance', json={}).status_code == 401
    enter(client)
    pin_cookie = client.cookies.get(pin.COOKIE)
    request = Request({'type':'http','headers':[(b'cookie',(pin.COOKIE+'='+pin_cookie).encode())]})
    with patch.object(auth, 'get_cookie_secret', return_value='test-only-secret'):
        assert auth._get_cookie_value_from_request(request, auth.USER_COOKIE_NAME) is None
    client.get('/showcase/logout')
    assert client.cookies.get(auth.USER_COOKIE_NAME) == google_cookie
    assert client.post('/showcase/performance', json={}).status_code == 401


def test_manual_refresh_is_still_bounded_and_requires_login(client):
    enter(client)
    with patch('showcase_api.cached_projection', return_value={'schema':1,'accounts':[]}) as read:
        response = client.post('/showcase/performance', json={'refresh':True}, headers={'origin':TEST_ORIGIN})
        assert response.status_code == 200
        read.assert_called_once_with(force=True)


def test_oversized_or_duplicate_login_fields_are_rejected(client):
    for body in ['pin='+('1'*200), 'pin=120034&pin=120034', 'pin=120034&other=1']:
        response = client.post('/showcase/login', content=body, headers={'origin':TEST_ORIGIN,'content-type':'application/x-www-form-urlencoded'})
        assert response.status_code == 400
