"""Fail closed before corrected QQQ backtests consume historical inputs.

This validates supplied, evidenced membership intervals, not prices or performance.
The archived fixed-cohort engine is deliberately not re-labelled as QQQ research.
"""
from datetime import date,datetime
import re
from zoneinfo import ZoneInfo

def require_historical_membership(manifest,sessions,*,decision_times=None):
    if manifest.get("status")!="VERIFIED_HISTORICAL_MEMBERSHIP":
        raise ValueError("QQQ歷史成分股尚未驗證；禁止使用今日名單回填或重跑QQQ績效")
    sessions=list(sessions)
    if sessions!=sorted(set(sessions)):
        raise ValueError("交易日必須唯一且依日期排序")
    if not isinstance(decision_times,dict) or set(decision_times)!=set(sessions):
        raise ValueError("缺少逐日實際決策時點（含提早收盤）；禁止只比公告日期")
    clocks={day:datetime.fromisoformat(value) for day,value in decision_times.items()}
    if any(clock.tzinfo is None or clock.astimezone(ZoneInfo("America/New_York")).date().isoformat()!=day for day,clock in clocks.items()):
        raise ValueError("決策時點必須含時區")
    intervals=sorted(manifest.get("intervals",[]),key=lambda r:r["from"])
    previous=None
    for record in intervals:
        start,end=date.fromisoformat(record["from"]),date.fromisoformat(record["through"])
        symbols=record["symbols"]
        if (start>end or previous is not None and start<=previous
                or record.get("basis")!="HISTORICAL_POINT_IN_TIME"
                or not isinstance(symbols,list) or not 95<=len(symbols)<=120
                or len(set(symbols))!=len(symbols) or not all(isinstance(s,str) and s for s in symbols)
                or not str(record.get("source","")).startswith("https://")
                or not re.fullmatch("[0-9a-f]{64}",record.get("sourceSha256",""))):
            raise ValueError("歷史名單日期、來源或完整性不符")
        known=datetime.fromisoformat(record["publishedAt"])
        if known.tzinfo is None:
            raise ValueError("歷史名單含未來資訊")
        previous=end
    schedule={}
    for session in sessions:
        day=date.fromisoformat(session)
        matched=[r for r in intervals if date.fromisoformat(r["from"])<=day<=date.fromisoformat(r["through"])]
        if len(matched)!=1:
            raise ValueError("歷史成分股缺口："+session)
        if datetime.fromisoformat(matched[0]["publishedAt"])>clocks[session]:
            raise ValueError("歷史名單於決策後才公布："+session)
        schedule[session]=frozenset(matched[0]["symbols"])
    if not schedule:raise ValueError("缺少正式交易日清單")
    return schedule
