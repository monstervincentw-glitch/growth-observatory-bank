"""Retry missing Taiwan daily NAV using archived prices and dated trades."""
from datetime import date
from decimal import Decimal
import gzip
import json
import os
import threading
import exchange_calendars as calendars
import pandas as pd
import requests
from core import compute_account, money

LOCK = threading.Lock()
BASE = "https://raw.githubusercontent.com/monstervincentw-glitch/growth-observatory-bank/research-data/observed-primary-inputs/TW/"


def archive(day):
    date.fromisoformat(day)
    r = requests.get(BASE + day + ".json.gz", timeout=20)
    r.raise_for_status()
    if len(r.content) > 8_000_000:
        raise ValueError("Archive too large")
    data = json.loads(gzip.decompress(r.content))
    if data.get("market") != "TW" or data.get("cutoff") != day or data.get("status") != "POINT_IN_TIME_INPUT_VERIFIED":
        raise ValueError("Unverified archive")
    return data


def sessions(start, end, market="TW"):
    return [str(d.date()) for d in calendars.get_calendar("XTAI" if market == "TW" else "XNYS").sessions_in_range(pd.Timestamp(start), pd.Timestamp(end))]


def plan(portfolios, transactions, history, cutoff, load=archive, markets=("TW",)):
    proposed, pending, cache = [], [], {}
    symbols = {t.get("symbol") for t in transactions if t.get("symbol")}
    def get(day):
        if day not in cache:
            data = load(day)
            # Keep only price fields used by the ledger, not full research
            # archives for every missing day. Fixed public URLs remain unchanged.
            cache[day] = {"stocks": {symbol: {"bars": [
                {"date": b.get("date"), "close": b.get("close")}
                for b in data.get("stocks", {}).get(symbol, {}).get("bars", [])]}
                for symbol in symbols}}
        return cache[day]
    try:
        newest = get(cutoff)
    except Exception:
        # A not-yet-published latest archive must not block older recoverable gaps.
        newest = {"stocks": {}}
    for p in portfolios:
        if p.get("market") not in markets:
            continue
        pid = p["id"]
        mine = [t for t in transactions if t.get("portfolio_id") == pid]
        starts = [str(t["trade_date"]) for t in mine if str(t.get("action")).upper() == "DEPOSIT"]
        if not starts or min(starts) > cutoff:
            continue
        existing = {str(r["date"]) for r in history if r.get("portfolio_id") == pid}
        for day in sessions(min(starts), cutoff, p["market"]):
            if day in existing:
                continue
            try:
                account = compute_account([t for t in mine if str(t.get("trade_date") or t.get("at", "")[:10]) <= day], pid)
                equity = Decimal(0)
                for symbol, quantity in account["positions"].items():
                    bars = [b for b in newest["stocks"].get(symbol, {}).get("bars", []) if b.get("date") == day]
                    if len(bars) != 1:
                        bars = [b for b in get(day)["stocks"].get(symbol, {}).get("bars", []) if b.get("date") == day]
                    if len(bars) != 1 or money(bars[0].get("close")) <= 0:
                        raise ValueError("Missing daily price")
                    equity += quantity * money(bars[0]["close"])
                proposed.append(dict(portfolio_id=pid, session_date=day, nav=account["cash"]+equity,
                                     cash=account["cash"], equity_value=equity, source="已保存核驗日線＋當日交易簿逐日補算"))
            except Exception:
                pending.append(day)
    return sorted(proposed, key=lambda r: (r["session_date"],r["portfolio_id"])), sorted(set(pending))


def run(store=None, snapshot=None, records=None):
    with LOCK:
        if store is None:
            from storage import PortfolioSheets, sheets_client
            client = sheets_client(json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]))
            store = PortfolioSheets(client, os.environ["PRIVATE_PORTFOLIO_SHEET_ID"])
        records = store.read_snapshot() if records is None else records
        portfolios = [p for p in records["portfolios"] if str(p.get("archived") or "").lower() != "true"]
        if not any(p.get("market") == "TW" for p in portfolios):
            return dict(status="NO_TW_ACCOUNTS", added=0, pending=[])
        if snapshot is None:
            from research import latest_research
            snapshot = latest_research(store.client)[0]["snapshot"]
        cutoff = snapshot["markets"]["TW"]["macro"]["marketAsOf"]
        if cutoff > date.today().isoformat():
            raise ValueError("Future close")
        def load(day):
            if day != cutoff:
                return archive(day)
            block = snapshot["markets"]["TW"]
            return {"stocks": {s["symbol"]: {"bars": [{"date": day, "close": s["close"]}]}
                               for s in block["stocks"] if s.get("integrity") is True
                               and not s.get("sourceError") and not s.get("marketEvent")
                               and s.get("priceDate") == day and s.get("close")}}
        proposed, pending = plan(portfolios, records["transactions"], records["nav"], cutoff, load)
        added = sum(bool(store.record_nav_snapshot(**r)) for r in proposed)
        # If filling an older hole, recompute only subsequent derived returns.
        # Keep all saved NAV amounts, trades and original source evidence intact.
        if added:
            from core import nav_extension
            from storage import NAV_HEADERS
            raw = store.nav_tab.get_all_values()
            history = store._decode_rows(raw[1:], NAV_HEADERS)
            transactions = store.transactions()
            earliest = {}
            for record in proposed:
                pid, day = record["portfolio_id"], record["session_date"]
                earliest[pid] = min(earliest.get(pid, day), day)
            edits = []
            for index, row in enumerate(raw[1:], 2):
                if len(row) < 6 or row[0] not in earliest or row[1] <= earliest[row[0]]:
                    continue
                previous = [h for h in history if h["portfolio_id"] == row[0] and h["date"] != row[1]]
                derived = nav_extension(transactions, row[0], previous, row[1], row[2], row[3], row[4])
                values = [derived[k] for k in ("daily_pnl", "daily_return", "cumulative_pnl")]
                if row[6:9] != values:
                    edits.append({"range": f"G{index}:I{index}", "values": [values]})
            if edits:
                store.nav_tab.batch_update(edits, value_input_option="RAW")
        saved = {(r["portfolio_id"], r["date"]) for r in (store.nav_snapshots() if added else records["nav"])}
        if not {(r["portfolio_id"],r["session_date"]) for r in proposed} <= saved:
            raise RuntimeError("Recovery readback failed")
        return dict(status="COMPLETE" if not pending else "PENDING_PRICES", added=added, through=cutoff, pending=pending)
