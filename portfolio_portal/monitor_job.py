"""Scheduled owner-only observation check from validated bank research.

Run with GOOGLE_SERVICE_ACCOUNT_JSON and PRIVATE_PORTFOLIO_SHEET_ID as
repository Actions secrets. No actual holdings or credentials are printed.
"""
from __future__ import annotations
import json
import os
from datetime import datetime, timezone

from research import latest_research
from monitor import portfolio_reviews, data_too_old
from core import compute_account, portfolio_value
from entry_basis import apply_official_baselines, sync_entry_baselines
from storage import PortfolioSheets, sheets_client


def run():
    credentials = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    private_id = os.environ.get("PRIVATE_PORTFOLIO_SHEET_ID")
    if not credentials or not private_id:
        raise RuntimeError("Private Google Sheet or owner service-account credentials not configured")
    client = sheets_client(json.loads(credentials))
    store = PortfolioSheets(client, private_id)
    entry, source, notes = latest_research(client)
    snapshot = entry["snapshot"]
    records = store.read_snapshot()
    portfolios = [p for p in records["portfolios"] if str(p.get("archived") or "").lower() != "true"]
    transactions = records["transactions"]
    baseline_result = "skipped"
    try:
        added = sync_entry_baselines(store, transactions, portfolios, snapshot)
        baseline_result = "recorded" if added else "unchanged"
        if added:
            records["baselines"] = [*records["baselines"], *added]
    except Exception as exc:
        baseline_result = exc.__class__.__name__
    try:
        transactions = apply_official_baselines(transactions, records["baselines"])
    except Exception as exc:
        baseline_result = exc.__class__.__name__
    current = portfolio_reviews(portfolios, transactions, snapshot, entry["batch"])
    changed = store.append_monitor_results(current)
    transitions = store.append_exit_transitions(current)
    from nav_recovery import run as recover_nav
    recovery = recover_nav(store, snapshot, records=records)
    nav_new_count = recovery['added']
    # Output aggregate status only. Never expose user positions, costs or trades in CI logs.
    print(json.dumps({
        "result":"complete", "source":source, "batch":entry["batch"],
        "market_dates":{m:snapshot["markets"][m]["macro"]["marketAsOf"] for m in ("US","TW")},
        "portfolio_count":len(portfolios), "monitored_position_count":len(current),
        "new_event_count":len(changed), "exit_transitions":len(transitions),
        "entry_baselines":baseline_result, "nav_snapshots_created":nav_new_count, "nav_recovery":recovery,
        "observation_warnings":len(notes),
        "at":datetime.now(timezone.utc).isoformat()
    },ensure_ascii=False))

    return {**recovery, "market_dates":{
        m:snapshot["markets"][m]["macro"]["marketAsOf"] for m in ("US","TW")}}


if __name__=="__main__":
    run()
