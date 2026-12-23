"""Incrementally advance all 42 three-report main-strategy accounts."""
from copy import deepcopy
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
import sys

import exchange_calendars as calendars
import numpy as np
import pandas as pd

from primary import adapt_factory, restore, risk
from primary_live import load_archive, sealed_engine, prices_and_rows, replay_funding
from live_etf import weekly_history
from market_inputs import continuation_macro_basis
from equity_ab import grouped_macro
from run import js
import three_report_kernel

ROOT = Path(__file__).resolve().parents[1]
VERSION = "three-report-main-ab"


def read(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = gzip.compress(json.dumps(js(data), ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode(), mtime=0)
    temp = path.with_suffix(".tmp")
    temp.write_bytes(encoded)
    temp.replace(path)


def gate(history, row):
    period = row.get("latest_period")
    if not isinstance(period, str):
        return False
    growth, margin = row.get("revenue_growth"), row.get("operating_margin")
    history[period] = [growth, margin]
    quarters = sorted(p for p in history if p <= period)[-3:]
    if len(quarters) != 3 or any(not 60 <= (pd.Timestamp(b)-pd.Timestamp(a)).days <= 120
                                for a,b in zip(quarters,quarters[1:])):
        return False
    values = [history[p] for p in quarters]
    if not all(pd.notna(v) and np.isfinite(v) for pair in values for v in pair):
        return False
    for i,drop in [(0,.10),(1,.05)]:
        a,b,c = [pair[i] for pair in values]
        if a>b+1e-12 and b>c+1e-12 and a-c>=drop-1e-12:
            return False
    return True


def run(inputs, output, through=None):
    destination = output/"three-report"/"US"
    checkpoint = destination/"state.json.gz"
    saved = read(checkpoint if checkpoint.exists() else ROOT/"data/three-report-main-seed.json.gz")
    webpath = destination/"release.json.gz"
    web = read(webpath if webpath.exists() else ROOT/"data/three-report-main-ab.json.gz")
    anchor = saved["through"]
    release = json.loads((inputs/"release.json").read_text())
    cutoff = release["snapshot"]["markets"]["US"]["macro"]["marketAsOf"]
    if through is not None:
        cutoff = min(cutoff, through)
    if cutoff <= anchor:
        return dict(status="NO_NEW_DATA",through=anchor,requested=cutoff,strategy=VERSION)
    sessions = calendars.get_calendar("XNYS").sessions_in_range(
        pd.Timestamp(anchor)+pd.Timedelta(days=1),pd.Timestamp(cutoff))
    archives = load_archive(inputs,"US",sessions.insert(0,pd.Timestamp(anchor)))
    missing = [str(d.date()) for d in sessions if d not in archives]
    if missing:
        return dict(status="WAITING_FOR_CONTINUITY",through=anchor,requested=cutoff,missing_sessions=missing,strategy=VERSION)
    engine,_,cfg = sealed_engine("US")
    _,kernel = adapt_factory(three_report_kernel,"US",engine)
    weekly,macro_evidence = weekly_history(inputs,pd.Timestamp(cutoff),use_cpi_estimate=True)
    macro = grouped_macro(weekly,"base").set_index("macro_vintage_date")
    frames = []
    charts = {}
    used_vintages = set()
    for day, archive in sorted(archives.items()):
        if day < pd.Timestamp(anchor):
            continue
        funding = replay_funding(macro.loc[:day].iloc[-1],cfg)
        if funding is None:
            raise ValueError(f"{day.date()} has no decisive macro vintage")
        if day > pd.Timestamp(anchor):
            used_vintages.add(funding['date'])
        scales = {}
        for symbol,stock in archive["stocks"].items():
            if stock.get("marketEvent"):
                continue
            overlap = next((b for b in stock["bars"] if b["date"]==anchor),None)
            if overlap is None:
                raise ValueError(f"{symbol} missing price overlap {anchor}")
            scales[symbol]=saved["prices"][symbol]/overlap["adjClose"]
        frame,quotes = prices_and_rows(archive,day,"US",funding,cfg,engine,scales)
        # A financial release is already bound to its archived availability.
        # Keep the fiscal-period release keys used by the announcement replay.
        frame["fundamental_release_key"]=frame["latest_period"]
        for index,row in frame.iterrows():
            hist = saved["financial_history"].setdefault(row.symbol,{})
            prev = sorted(p for p in hist if p < row.latest_period) if isinstance(row.latest_period,str) else []
            if prev:
                frame.at[index,"prior_release_growth"],frame.at[index,"prior_release_margin"]=hist[prev[-1]]
            frame.at[index,"guard_pass"]=gate(hist,row)
        frames.append(frame)
        for symbol,quote in quotes.items():
            charts.setdefault(symbol,{})[day]=quote
    panel=pd.concat(frames,ignore_index=True)
    panel["fundamental_good"]=engine.fundamental_good(panel,cfg)
    indexes={}
    ranked={}
    for day,frame in panel.groupby("signal_date",sort=True):
        indexes[day]=frame.set_index("symbol").to_dict("index")
        eligible=frame.fundamental_good & frame.funding_good & frame.tradable & frame.guard_pass.eq(True)
        ranked[day]=frame.loc[eligible].sort_values(
            ["fundamental_value_score","symbol"],ascending=[False,True]).to_dict("records")
    charts={s:pd.DataFrame.from_dict(rows,orient="index") for s,rows in charts.items()}
    charts["QQQ"]=pd.DataFrame(index=pd.DatetimeIndex(sorted(indexes)))
    new_accounts={}
    summaries=[]
    for key,account in saved["accounts"].items():
        state=restore(account["state"],"US") if "pending" in account["state"] else deepcopy(account["state"])
        old=account["summary"]
        variant=key[-1]
        year=key.split("_")[1]
        if "pending" not in state:
            for p in state["positions"].values():
                for field in ("entry_date","entry_signal_date","entry_financial_event","entry_macro_vintage"):
                    if p.get(field):p[field]=pd.Timestamp(p[field])
            signal_rows=saved["anchor_rows"]
            rows={r["symbol"]:r for r in signal_rows}
            for r in rows.values():
                for k,v in list(r.items()):
                    if v is None:r[k]=np.nan
            exits={s:reason for s,p in state["positions"].items()
                   if (reason:=three_report_kernel.financial_exit(rows[s],p,cfg,"event_no_divergence"))}
            candidates=[r for r in signal_rows if r["fundamental_good"] and r["funding_good"]
                        and r["tradable"] and r["guard_pass"]]
            candidates.sort(key=lambda r:(-r["fundamental_value_score"],r["symbol"]))
            entries=three_report_kernel.core_entries(candidates,state["positions"],exits,state["blocked"],cfg,"event_no_divergence")
            state["pending"]={"signal_date":pd.Timestamp(anchor),"exits":exits,"entries":entries}
            indexes[pd.Timestamp(anchor)]=rows
            ranked[pd.Timestamp(anchor)]=candidates
        result=kernel(None,charts,cfg|{"start":sessions[0],"end":sessions[-1]},"event_no_divergence",
                      lookups=(ranked,indexes),extras=variant=="B",checkpoint=state)
        daily,closed,orders,positions,_,state=result
        assert daily.cash_usd.min()>=-1e-5 and daily.core_positions.max()<=10
        assert variant=="B" or daily.positions.max()<=10
        assert abs(state["cash"]+positions.market_value.sum()-daily.nav_usd.iloc[-1])<1e-5
        cohort=web["cohorts"][year]
        column=1 if variant=="A" else 2
        if variant=="A":
            cohort["nav"].extend([[str(d.date()),float(n),None] for d,n in daily.nav.items()])
        else:
            for d,n in daily.nav.items():
                point=next(p for p in reversed(cohort["nav"]) if p[0]==str(d.date()))
                point[column]=float(n)
        if len(orders):
            cohort["orders"][variant].extend(js(orders.to_dict("records")))
        cohort["positions"][variant]=js(positions.to_dict("records"))
        nav=pd.Series([p[column] for p in cohort["nav"]],index=pd.to_datetime([p[0] for p in cohort["nav"]]))
        stats=risk(nav)
        summary=old|{"total_return":stats["cumulative"],"cagr":stats["cagr"],"max_drawdown":stats["max_drawdown"],
                     "sessions":stats["sessions"],"end":cutoff,
                     "buys":int(old["buys"])+int(orders.action.eq("BUY").sum()) if len(orders) else int(old["buys"]),
                     "sells":int(old["sells"])+len(closed),
                     "extra_buys":int(old["extra_buys"])+int(orders.position_type.eq("extra").sum()) if len(orders) else int(old["extra_buys"]),
                     "max_holdings":max(int(old["max_holdings"]),int(daily.positions.max()))}
        new_accounts[key]={"summary":summary,"state":state}
        summaries.append(summary)
    web["summary"]=summaries
    web["through"]=cutoff
    web["updatedAt"]=datetime.now(timezone.utc).isoformat()
    basis = continuation_macro_basis(macro_evidence, used_vintages)
    # Keep the estimate disclosure after later releases no longer need October.
    if basis['researchEstimates'] or not web.get('macroBasis'):
        web['macroBasis'] = basis
    assert all(p[1] is not None and p[2] is not None for c in web["cohorts"].values() for p in c["nav"])
    saved.update(accounts=new_accounts,through=cutoff,
                 prices={s:float(p.iloc[-1].adj_close) for s,p in charts.items() if s!="QQQ"})
    write(webpath,web)
    write(checkpoint,saved)
    status=dict(status="VERIFIED",through=cutoff,requested=cutoff,strategy=VERSION,cohorts=42,
                added_sessions=len(sessions),updatedAt=web["updatedAt"],macroBasis=web['macroBasis'])
    (destination/"status.json").write_text(json.dumps(status))
    return status


if __name__=="__main__":
    print(json.dumps(run(Path(sys.argv[1]),Path(sys.argv[2]))))
