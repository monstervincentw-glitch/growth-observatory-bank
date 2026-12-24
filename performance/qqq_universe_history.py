"""Fail closed before corrected QQQ backtests consume historical inputs.

This validates supplied, evidenced membership intervals, not prices or performance.
The archived fixed-cohort engine is deliberately not re-labelled as QQQ research.
"""
from datetime import date,datetime
import re

def require_historical_membership(manifest,sessions):
    if manifest.get("status")!="VERIFIED_HISTORICAL_MEMBERSHIP":
        raise ValueError("QQQ歷史成分股尚未驗證；禁止使用今日名單回填或重跑QQQ績效")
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
        if known.tzinfo is None or known.date()>start:
            raise ValueError("歷史名單含未來資訊")
        previous=end
    schedule={}
    for session in sessions:
        day=date.fromisoformat(session)
        matched=[r for r in intervals if date.fromisoformat(r["from"])<=day<=date.fromisoformat(r["through"])]
        if len(matched)!=1:
            raise ValueError("歷史成分股缺口："+session)
        schedule[session]=frozenset(matched[0]["symbols"])
    if not schedule:raise ValueError("缺少正式交易日清單")
    return schedule
