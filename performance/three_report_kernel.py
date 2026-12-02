"""Continue the announcement-clock three-report A/B strategy from saved account states."""
import inspect
from itertools import islice
import numpy as np
from equity_ab import replace_once

MAX_CORE = 10
SCORE = "fundamental_value_score"
KIND = "position_type"
TARGET = .1

def financial_exit(row, entry, cfg, strategy):
    """A confirmed deterioration can trigger without other preliminary fields."""
    if strategy=="event_hold_after_entry":
        return ""
    result=[]
    if row["macro_status"]!="vintage_verified":
        result.append("macro_data_unavailable")
    elif row["macro_stress"]>=cfg["exit_macro_stress"]:
        result.append("funding_conditions_weakened")
    if row.get("early_partial",False) is not True:
        if row["financial_status"]!="ok" or not all(np.isfinite(row.get(c,np.nan)) for c in
                       ("revenue_growth","quarterly_growth","operating_margin","cfo_margin")):
            result.append("financial_data_unavailable")
            return ";".join(result)
    for key,threshold,reason,strict in (
        ("revenue_growth",cfg["entry_revenue_growth"],"revenue_growth_below_10pct",True),
        ("quarterly_growth",0,"quarterly_revenue_decline",True),
        ("operating_margin",0,"operating_margin_nonpositive",False),
        ("cfo_margin",0,"operating_cashflow_nonpositive",False),
    ):
        value=row.get(key,np.nan)
        if np.isfinite(value) and (value<threshold if strict else value<=threshold):
            result.append(reason)
    for key,prev,drop,prefix in (
        ("revenue_growth","growth",cfg["exit_revenue_growth_drop"],"revenue_growth_drop"),
        ("operating_margin","margin",cfg["exit_operating_margin_drop"],"margin_drop"),
    ):
        value=row.get(key,np.nan)
        if not np.isfinite(value):
            continue
        for base,suffix in ((row.get("prior_release_"+prev,np.nan),"release"),
                            (entry.get("entry_"+key,np.nan),"entry")):
            if np.isfinite(base) and value<=base-drop+1e-12:
                result.append(prefix+"_since_"+suffix)
    if row["financial_status"]=="ok" and row.get("financial_age_days",np.nan)>cfg["maximum_financial_age_days"]:
        result.append("financial_data_stale")
    return ";".join(result)


def strict_excess(cash, nav):
    return cash - nav * TARGET > max(1e-8, abs(nav) * 1e-12)


def allowed(row, positions, planned_exits, blocked):
    symbol = row["symbol"]
    return (symbol not in positions and symbol not in planned_exits and
            blocked.get(symbol) != row["fundamental_release_key"])


def core_entries(rows, positions, planned_exits, blocked, cfg, strategy):
    occupied = sum(p[KIND] == "core" and s not in planned_exits for s, p in positions.items())
    ranked = (row for row in rows if allowed(row, positions, planned_exits, blocked))
    return list(islice(ranked, max(0, MAX_CORE - occupied)))


def select_extra(positions, rows, ranked, blocked):
    if sum(p[KIND] == "core" for p in positions.values()) != MAX_CORE:
        return None, np.nan
    scores = [rows[s][SCORE] for s in positions]
    if not all(np.isfinite(scores)):
        return None, np.nan
    strongest = max(scores)
    # The pre-ranked list starts with the strongest candidate. After buying it,
    # none of the lower-ranked candidates could beat the new strongest holding.
    candidate = next((row for row in ranked if row[SCORE] > strongest
                      and allowed(row, positions, {}, blocked)), None)
    return candidate, strongest


def build_us(original):
    global eng
    eng = original
    code = inspect.getsource(eng.run_strategy)
    swaps = [
        ('cost_bps=None):', 'cost_bps=None,lookups=None,extras=False,partial=False):'),
        ('    groups={pd.Timestamp(d):g for d,g in panel.groupby("signal_date",sort=True)}\n'
         '    index={d:g.set_index("symbol").to_dict("index") for d,g in groups.items()}', '    groups,index=lookups'),
        ('            for row in pending["entries"]:', '''            def opening_entries():
                for row in pending["entries"]:
                    yield row, "core", np.nan
                if extras and strict_excess(cash,nav_open):
                    signal_date = pending["signal_date"]
                    row,strongest=select_extra(positions,index[signal_date],groups[signal_date],blocked)
                    if row is not None:
                        yield row, "extra", strongest
            for row,kind,strongest in opening_entries():'''),
        ('                cash-=budget;spent_cost+=fee;turnover+=gross', '''
                cash_before=cash
                cash-=budget;spent_cost+=fee;turnover+=gross'''),
        ('"symbol":symbol,"units":units,"entry_index":i,', '"symbol":symbol,"units":units,"entry_index":i,"position_type":kind,'),
        ('"reason":"fundamentals_and_funding_and_divergence" if strategy!="event_no_divergence" else "fundamentals_and_funding"',
         '"reason":"excess_cash_high_score" if kind=="extra" else "fundamentals_and_funding",'
         '"position_type":kind,"score":row["fundamental_value_score"],"max_held_score":strongest,'
         '"cash_before_usd":cash_before,"nav_open_usd":nav_open'),
        ('"positions":len(positions),"cost_usd"', '"positions":len(positions),'
         '"core_positions":sum(p["position_type"]=="core" for p in positions.values()),"cost_usd"'),
    ]
    for old, new in swaps:
        code = replace_once(code, old, new)
    scope = dict(vars(eng), entry_candidates=core_entries, exit_reason=financial_exit,
                 strict_excess=strict_excess, select_extra=select_extra)
    exec(compile(code, eng.__file__, "exec"), scope)
    return scope["run_strategy"]


