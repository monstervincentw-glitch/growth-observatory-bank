"""Render an owner dashboard with synthetic saved data and all source fetches forbidden."""
from pathlib import Path
from unittest.mock import Mock,patch
from streamlit.testing.v1 import AppTest
from test_showcase_projection import fixture


def test_private_dashboard_reads_saved_inputs_without_loading_bank_research():
    raw,snapshot=fixture()
    raw['portfolios'][0].update(name='Synthetic',currency='USD',archived='false',note='')
    raw['transitions']=[]
    snapshot['markets']['TW']={'stocks':[],'macro':{'marketAsOf':'2026-12-01','decision':'unknown'}}
    store=Mock();store.read_snapshot.return_value=raw
    class Owner(dict):
        is_logged_in=True
    owner=Owner(email='owner@example.test',email_verified=True)
    publication={'revision':'synthetic','snapshot':snapshot,'statuses':{}}
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'portfolio_portal/app.py'))
    app.secrets={'owner_email':'owner@example.test','google_service_account':{},'private_portfolio_sheet_id':'synthetic'}
    with patch('streamlit.user',owner),patch('storage.sheets_client',return_value=Mock()),patch('storage.PortfolioSheets',return_value=store),patch('private_publication.cached_read',return_value=publication),patch('research.latest_research',side_effect=AssertionError('Page read must not read bank research')):
        app.run(timeout=20)
        assert not app.exception, [e.message for e in app.exception]
        assert app.button(key='read_latest').label=='讀取最新資料'
        app.button(key='read_latest').click().run(timeout=20)
        assert not app.exception, [e.message for e in app.exception]
    store.live_quotes.assert_not_called()
