import base64
import copy
from datetime import date
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portfolio_portal"))
from showcase_projection import project, alias
import showcase_api


def fixture():
    txs = [dict(id="private-deposit", portfolio_id="secret-pid", at="2026-11-11T09:00:00Z", trade_date="2026-11-11", action="DEPOSIT", cash_amount="10000"),
           dict(id="private-buy", portfolio_id="secret-pid", at="2026-11-11T10:00:00Z", trade_date="2026-11-11", action="BUY", symbol="TEST", quantity="10", price="100", fee="10"),
           dict(id="private-sell", portfolio_id="secret-pid", at="2026-11-20T10:00:00Z", trade_date="2026-11-20", action="SELL", symbol="TEST", quantity="4", price="120", fee="4")]
    raw = dict(portfolios=[dict(id="secret-pid", name="NEVER_SHOW_NAME", market="US", strategy="A", created_at="2026-11-11", note="PRIVATE_NOTE")],
               transactions=txs, nav=[dict(portfolio_id="secret-pid", date="2026-11-11", nav="9990"), dict(portfolio_id="secret-pid", date="2026-11-30", nav="10266")], baselines=[])
    stock = dict(symbol="TEST", name="Example Company", integrity=True, sourceError=None, marketEvent=None, close=130, priceDate="2026-12-01", financial={}, evaluation={})
    return raw, dict(markets={"US": dict(macro=dict(marketAsOf="2026-12-01"), stocks=[stock])})


class ProjectionTests(unittest.TestCase):
    def test_whitelist_and_fee_adjusted_returns(self):
        raw, snapshot = fixture()
        before = copy.deepcopy(raw)
        payload = project(raw, snapshot, today=date(2026,12,2))
        account = payload["accounts"][0]
        self.assertEqual(raw, before)
        encoded = json.dumps(payload)
        for secret in ("secret-pid", "NEVER_SHOW_NAME", "PRIVATE_NOTE", "private-buy", "quantity", "avg_cost", "cash_amount", "10000", "market_value", "ledger_id"):
            self.assertNotIn(secret, encoded)
        self.assertEqual(account["label"], "A 帳戶")
        self.assertAlmostEqual(account["totalReturnPct"], .0246)  # 8990+476+780
        self.assertAlmostEqual(account["exits"][0]["returnPct"], (476-404)/404)
        self.assertEqual(account["exits"][0]["status"], "部分出場")
        self.assertAlmostEqual(account["holdings"][0]["returnPct"], (780-606)/606)

    def test_external_flow_not_misreported(self):
        raw, snapshot = fixture()
        raw["transactions"].append(dict(id="deposit2", portfolio_id="secret-pid", at="2026-11-25", trade_date="2026-11-25", action="DEPOSIT", cash_amount="2000"))
        account = project(raw,snapshot,today=date(2026,12,2))["accounts"][0]
        self.assertIsNone(account["totalReturnPct"])
        self.assertEqual(account["curve"], [])

    def test_missing_quote_remains_visible_and_unknown(self):
        raw, snapshot = fixture()
        snapshot["markets"]["US"]["stocks"][0]["integrity"] = False
        account = project(raw,snapshot,today=date(2026,12,2))["accounts"][0]
        self.assertEqual(account["holdings"][0]["symbol"], "TEST")
        self.assertIsNone(account["holdings"][0]["returnPct"])
        self.assertEqual(account["holdings"][0]["status"], "無法判定")
        self.assertEqual(account["navAsOf"], "2026-11-30")

    def test_stale_previous_year_is_not_labeled_current_year(self):
        raw,snapshot=fixture()
        account=project(raw,snapshot,today=date(2027,1,1))["accounts"][0]
        self.assertIsNone(account["ytdReturnPct"])

    def test_archived_keeps_alias_slot_and_input_order_independent(self):
        raw, snapshot = fixture()
        p = copy.deepcopy(raw["portfolios"][0]); p.update(id="older-id", created_at="2026-01-01", archived="true")
        raw["portfolios"].append(p)
        accounts = project(raw,snapshot,today=date(2026,12,2))["accounts"]
        self.assertEqual(accounts[1]["label"], "B 帳戶")
        self.assertEqual(alias(26), "AA")

    def test_bad_account_does_not_expose_raw_error(self):
        raw,snapshot=fixture();raw["transactions"][1]["quantity"]="999999"
        account=project(raw,snapshot,today=date(2026,12,2))["accounts"][0]
        self.assertTrue(account["unavailable"])
        self.assertNotIn("secret",json.dumps(account))

    def test_signature_replay_and_stale_requests_rejected(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
        key=Ed25519PrivateKey.generate();stamp="1796212800";nonce="a"*32
        headers={"x-showcase-time":stamp,"x-showcase-nonce":nonce,
                 "x-showcase-signature":base64.b64encode(key.sign(f"GET\n{showcase_api.PATH}\n{stamp}\n{nonce}".encode())).decode()}
        public=base64.b64encode(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)).decode()
        with patch.object(showcase_api,"PUBLIC_KEY",public),patch.object(showcase_api,"_seen",{}):
            self.assertTrue(showcase_api.verify(headers,now=int(stamp)))
            self.assertFalse(showcase_api.verify(headers,now=int(stamp)))
            self.assertFalse(showcase_api.verify(headers,now=int(stamp)+121))
            self.assertFalse(showcase_api.verify({},now=int(stamp)))

    def test_http_route_denies_unsigned_and_mutations(self):
        from starlette.applications import Starlette
        from starlette.routing import Route
        from starlette.testclient import TestClient
        client=TestClient(Starlette(routes=[Route(showcase_api.PATH,showcase_api.endpoint,methods=["GET","POST","PUT","DELETE","PATCH"])]))
        with patch.object(showcase_api,"read_projection",side_effect=AssertionError("Must not read")):
            self.assertEqual(client.get(showcase_api.PATH).status_code,401)
            for method in ("post","put","delete","patch"):
                self.assertEqual(getattr(client,method)(showcase_api.PATH).status_code,405)
            self.assertEqual(client.get(showcase_api.PATH+"?raw=true").status_code,405)

    def test_projection_path_has_no_storage_writes(self):
        import inspect
        source=inspect.getsource(showcase_api.read_projection)
        for op in (".append_row(",".values_append(",".update(","PortfolioSheets(",".add_worksheet("):
            self.assertNotIn(op,source)
        self.assertIn("spreadsheets.readonly",source)


if __name__ == "__main__":
    unittest.main()
