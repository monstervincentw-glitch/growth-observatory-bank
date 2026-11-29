"""Read the main strategy's live buy gate for the current financial release."""

import json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def _initial_releases():
    path = Path(__file__).resolve().parents[1] / "data" / "three-report-entry-current.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def three_report_entry(stock):
    financial = stock.get("financial") or {}
    gate = stock.get("three_report_entry") or {}
    if gate.get("status") in ("pass", "blocked", "insufficient"):
        periods = gate.get("periods") or []
        if gate["status"] == "insufficient" or (
                periods and periods[-1]["period"] == financial.get("latest_period")):
            return gate

    # The first deployment can use the existing published batch before the
    # publisher emits the new field. Never reuse it for a different release.
    key = stock.get("key") or ""
    market = _initial_releases().get(key.partition(":")[0], {})
    entry = market.get("stocks", {}).get(key)
    if (entry and entry["releaseKey"] == financial.get("fundamental_release_key")
            and (stock.get("priceDate") or "") >= market["marketAsOf"]):
        return entry
    return {"status": "insufficient", "reasons": []}
