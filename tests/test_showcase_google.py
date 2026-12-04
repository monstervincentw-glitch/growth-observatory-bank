import json
import os
import sys
from pathlib import Path
from unittest.mock import patch, AsyncMock
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"portfolio_portal"))
from starlette.applications import Starlette
from starlette.testclient import TestClient
from streamlit.web.server.starlette import starlette_auth_routes as auth
import showcase_web as web


class GoogleShowcaseTests(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,{"STREAMLIT_COOKIE_SECRET":"test-only-secret","PORTFOLIO_OWNER_EMAIL":"owner@example.com","PORTFOLIO_PUBLIC_URL":"https://private.test"})
        self.env.start()
        self.secret=patch.object(auth,"get_cookie_secret",return_value="test-only-secret")
        self.secret.start()
        self.client=TestClient(Starlette(routes=web.routes()),base_url="https://private.test")
    def tearDown(self):
        self.secret.stop();self.env.stop()
    def identity(self,**changes):
        info={"email":"owner@example.com","email_verified":True,"is_logged_in":True,"origin":"https://private.test"}|changes
        value=auth.create_signed_value("test-only-secret",auth.USER_COOKIE_NAME,json.dumps(info)).decode()
        self.client.cookies.set(auth.USER_COOKIE_NAME,value)
    def test_anonymous_page_has_google_login_and_no_private_content(self):
        r=self.client.get('/showcase')
        self.assertIn('使用 Google 帳號登入',r.text)
        self.assertNotIn('目前持有標的',r.text)
        self.assertEqual(self.client.post('/showcase/performance',json={}).status_code,401)
    def test_only_verified_owner_cookie_from_original_origin_passes(self):
        for info in ({"email":"other@example.com"},{"email_verified":False},{"origin":"https://evil.test"},{"is_logged_in":False}):
            self.identity(**info)
            self.assertEqual(self.client.post('/showcase/performance',json={},headers={"origin":"https://private.test"}).status_code,401)
        self.client.cookies.set(auth.USER_COOKIE_NAME,'tampered')
        self.assertEqual(self.client.post('/showcase/performance',json={}).status_code,401)
    def test_owner_reads_existing_projection_only(self):
        self.identity()
        with patch('showcase_api.cached_projection',return_value={"schema":1,"accounts":[]}):
            r=self.client.post('/showcase/performance',json={},headers={"origin":"https://private.test"})
            self.assertEqual(r.status_code,200)
            self.assertEqual(r.json(),{"schema":1,"accounts":[]})
        self.assertEqual(r.headers['cache-control'],'private, no-store')
        self.assertEqual(self.client.get('/showcase/performance').status_code,405)
        self.assertEqual(self.client.post('/showcase/performance',json={},headers={"origin":"https://evil.test"}).status_code,403)
        self.assertEqual(self.client.delete('/showcase/performance').status_code,405)
        page=self.client.get('/showcase')
        self.assertIn('/showcase/performance',page.text)
        self.assertNotIn('chatgpt',page.text.lower())
    def test_return_marker_cannot_redirect_elsewhere(self):
        from starlette.responses import RedirectResponse
        provider = type('Provider', (), {'authorize_redirect': AsyncMock(return_value=RedirectResponse('https://accounts.google.com/authorize'))})()
        with patch.object(auth, '_create_oauth_client', return_value=(provider, 'https://private.test/oauth2callback')):
            r=self.client.get('/showcase/login',follow_redirects=False)
        self.assertEqual(r.headers['location'],'https://accounts.google.com/authorize')
        self.assertEqual(provider.authorize_redirect.await_args.kwargs['prompt'], 'select_account')
        self.assertTrue(provider.authorize_redirect.await_args.kwargs['state'].startswith(web.STATE_PREFIX))
        marker = next(c for c in r.headers.get_list('set-cookie') if c.startswith(web.COOKIE+'='))
        self.assertIn('HttpOnly',marker)
        self.assertIn('Secure',marker)
        req=type('Request',(),{'cookies':{web.COOKIE:web.serializer().dumps('showcase')}})()
        self.assertTrue(web.returning(req))
        req.cookies[web.COOKIE]=web.serializer().dumps('https://evil.test')
        self.assertFalse(web.returning(req))
    def test_logout_clears_identity_and_returns_to_display(self):
        self.identity()
        r=self.client.get('/showcase/logout',follow_redirects=False)
        self.assertEqual(r.headers['location'],'/showcase')
        self.assertIn('Max-Age=0',r.headers['set-cookie'])

if __name__=='__main__':unittest.main()


def test_manual_refresh_requires_owner_and_original_origin():
    case = GoogleShowcaseTests()
    case.setUp()
    try:
        case.identity()
        with patch('showcase_api.cached_projection', return_value={'schema':1,'accounts':[]}) as read:
            response = case.client.post('/showcase/performance',json={'refresh':True},headers={'origin':'https://private.test'})
            assert response.status_code == 200
            read.assert_called_once_with(force=True)
        assert case.client.post('/showcase/performance',json={'refresh':True},headers={'origin':'https://evil.test'}).status_code == 403
    finally:
        case.tearDown()
