"""Pure allowlisted performance projection. No storage mutations or raw IDs."""
from datetime import date, datetime, timezone
from decimal import Decimal
import math

from core import compute_account, money, portfolio_value
from entry_basis import apply_official_baselines
from monitor import review_holding, data_too_old
from quotes import valuation_curve_rows, pool_reference_valuation


def alias(index):
    text = ""
    while index >= 0:
        text = chr(65 + index % 26) + text
        index = index // 26 - 1
    return text


def ratio(value, base):
    if base <= 0:
        return None
    result = float(value / base)
    if not math.isfinite(result):
        raise ValueError("Invalid ratio")
    return result


def closed_trades(transactions):
    lots, result = {}, []
    for tx in transactions:
        action, symbol = tx["action"].upper(), tx.get("symbol", "").upper()
        day = tx.get("trade_date") or tx.get("at", "")[:10]
        if action == "BUY":
            qty = money(tx["quantity"])
            lots.setdefault(symbol, []).append([qty, (qty * money(tx["price"]) + money(tx.get("fee"))) / qty, day])
        elif action == "SELL":
            qty, remaining, cost, first = money(tx["quantity"]), money(tx["quantity"]), Decimal(0), None
            for lot in lots.get(symbol, []):
                used = min(remaining, lot[0])
                if used:
                    first = first or lot[2]
                    cost += used * lot[1]
                    remaining -= used
                    lot[0] -= used
            if remaining > 0:
                raise ValueError("Oversell")
            proceeds = qty * money(tx["price"]) - money(tx.get("fee"))
            result.append({"symbol": symbol, "entryDate": first, "exitDate": day,
                           "returnPct": ratio(proceeds - cost, cost),
                           "status": "部分出場" if any(l[0] > 0 for l in lots[symbol]) else "已出場"})
    return result


def project_account(p, label, raw, snapshot, pools, today):
    pid, market = p["id"], p["market"]
    txs = sorted((t for t in raw["transactions"] if t["portfolio_id"] == pid),
                 key=lambda t: (t.get("trade_date") or t.get("at", "")[:10], t.get("at", ""), t.get("id", "")))
    # Reject unexpected external flows, rather than display a misleading ratio.
    deposits = [t for t in txs if t["action"].upper() == "DEPOSIT"]
    flows_ok = bool(deposits) and len({t["trade_date"] for t in deposits}) == 1 and not any(t["action"].upper() == "WITHDRAW" for t in txs)
    principal = sum((money(t["cash_amount"]) for t in deposits), Decimal(0))
    start = min((t["trade_date"] for t in deposits), default=None)
    block = snapshot["markets"][market]
    signal_day = block["macro"]["marketAsOf"]
    basis = apply_official_baselines(txs, raw.get("baselines", []))
    account = compute_account(basis, pid)
    research_valued = portfolio_value(account, block)
    valued, info = research_valued, {"date": signal_day, "source": "已保存持股收盤行情", "fallback": False}
    if market in pools:
        valued, info = pool_reference_valuation(account, block, pools[market], market, today=today)
    later_trade = any((t.get("trade_date") or t.get("at", "")[:10]) > info["date"] for t in txs)
    history = [r for r in raw.get("nav", []) if r["portfolio_id"] == pid and r.get("date") and r["date"] <= today.isoformat()]
    history = valuation_curve_rows(history, valued, info, pid, txs)
    dated = {}
    for r in history:
        date.fromisoformat(r["date"])
        nav = money(r["nav"])
        if nav < 0 or (r["date"] in dated and dated[r["date"]] != nav):
            raise ValueError("Conflicting NAV")
        if start and r["date"] >= start:
            dated[r["date"]] = nav
    points = [{"date": d, "index": ratio(n, principal) * 100} for d, n in sorted(dated.items())] if flows_ok and principal > 0 else []
    if points:
        points.insert(0, {"date": start, "index": 100, "inception": True})
    from nav_recovery import sessions
    missing_days = [d for d in sessions(start, info["date"], market) if d not in dated] if start and start <= info["date"] else []
    end = points[-1]["date"] if points else None
    cumulative = points[-1]["index"] / 100 - 1 if points else None
    peak, drawdown = 100., 0.
    for point in points:
        peak = max(peak, point["index"])
        drawdown = min(drawdown, point["index"] / peak - 1)
    ytd = None
    if end and end[:4] == str(today.year):
        if start[:4] == end[:4]:
            ytd = cumulative
        else:
            previous = [n for d, n in sorted(dated.items()) if d[:4] < end[:4]]
            if previous:
                ytd = ratio(dated[end] - previous[-1], previous[-1])
    valued_by_symbol = {h["symbol"]: h for h in valued["holdings"]}
    research_by_symbol = {h["symbol"]: h for h in research_valued["holdings"]}
    stocks = {s["symbol"]: s for s in block["stocks"]}
    holdings = []
    for symbol in account["positions"]:
        h = valued_by_symbol.get(symbol)
        rh = research_by_symbol.get(symbol)
        status = "無法判定"
        if not data_too_old(signal_day, today=today):
            target = rh or {"stock": stocks.get(symbol, {"symbol": symbol, "integrity": False, "financial": {}, "evaluation": {}}),
                            "symbol": symbol, "lots": account["lots"][symbol]}
            status = review_holding(target, p["strategy"], block["macro"])["status"]
        holdings.append({"symbol": symbol, "name": stocks.get(symbol, {}).get("name") or symbol,
                         "weightPct": ratio(h["value"], valued["nav"]) if h and valued["nav"] and not later_trade else None,
                         "returnPct": ratio(h["pnl"], h["cost"]) if h and not later_trade else None,
                         "status": status, "entryDate": min(l["at"][:10] for l in account["lots"][symbol])})
    return {"key": "account-" + label.lower(), "label": label + " 帳戶", "market": market,
            "archived": str(p.get("archived", "")).lower() == "true", "startDate": start,
            "navAsOf": end, "valuationAsOf": info["date"], "signalAsOf": signal_day,
            "totalReturnPct": cumulative, "ytdReturnPct": ytd,
            "maxDrawdownPct": drawdown if points else None,
            "cashWeightPct": ratio(account["cash"], valued["nav"]) if valued["nav"] and not later_trade else None,
            "curve": points, "holdings": holdings, "exits": closed_trades(txs),
            "notice": "偵測到組合內追加或提領，暫停顯示報酬率" if not flows_ok else ("尚無可用淨值紀錄" if not points else (f"尚缺 {len(missing_days)} 個交易日淨值，等待行情補齊" if missing_days else None))}


def project(raw, snapshot, pools=None, today=None):
    today = today or datetime.now(timezone.utc).date()
    portfolios = sorted(raw["portfolios"], key=lambda p: (p.get("created_at", ""), p["id"]))
    if len({p["id"] for p in portfolios}) != len(portfolios):
        raise ValueError("Duplicate portfolio")
    result = []
    for i, p in enumerate(portfolios):
        label = alias(i)
        try:
            if p["market"] not in {"US", "TW"}:
                raise ValueError("Unsupported market")
            result.append(project_account(p, label, raw, snapshot, pools or {}, today))
        except (KeyError, ValueError, TypeError, ArithmeticError):
            result.append({"key": "account-" + label.lower(), "label": label + " 帳戶", "unavailable": True,
                           "notice": "此組合資料待確認，暫停顯示績效"})
    return {"schema": 1, "generatedAt": datetime.now(timezone.utc).isoformat(), "accounts": result}
