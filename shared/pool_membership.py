"""Versioned, additive live membership; archived cohorts remain readable."""
from functools import lru_cache
import hashlib
import json
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

CONTRACT = json.loads(Path(__file__).with_name("research-contract.json").read_text())
POLICY = "baseline-plus-qqq-v1"

def pool_version(symbols):
    raw=json.dumps(sorted(symbols),separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()[:16]

def validate_membership(market, stocks, macro, generated):
    symbols=[s["symbol"] for s in stocks]
    if len(set(symbols))!=len(symbols):raise ValueError("研究池代號重複")
    pool=macro.get("researchPool")
    if market!="US" or not pool:
        if len(symbols)!=CONTRACT["counts"][market]:raise ValueError("原研究池不完整")
        return len(symbols)
    base=set(CONTRACT["baselineSymbols"]["US"])
    members=pool.get("members",[])
    extra=[m["symbol"] for m in members]
    all_symbols=base|set(extra)
    if (pool.get("schema")!=1 or pool.get("policy")!=POLICY or len(extra)!=len(set(extra))
            or base.intersection(extra) or len(all_symbols)>1000
            or pool.get("version")!=pool_version(all_symbols)
            or not base.issubset(symbols) or not set(symbols).issubset(all_symbols)
            or pool.get("observationSymbols")!=sorted(symbols)):
        raise ValueError("研究池版本或完整名單不符")
    if pool.get("selectionPolicy"):
        selected=pool.get("latestQQQSymbols",[])
        if (pool["selectionPolicy"]!=SELECTION_POLICY or not 95<=len(selected)<=120
                or len(set(selected))!=len(selected) or not set(selected).issubset(all_symbols)
                or pool.get("universeVersion")!=pool_version(selected)
                or not pool.get("selectionConfiguredAt") or not pool.get("sourceHash")):
            raise ValueError("QQQ選股名單版本不符")
    for item in members:
        if not item.get("name") or not item.get("sourceAsOf") or item.get("source")!="Invesco QQQ":
            raise ValueError("新增股票缺少來源")
        seen=datetime.fromisoformat(item["firstSeenAt"].replace("Z","+00:00"))
        at=datetime.fromisoformat(generated.replace("Z","+00:00"))
        seen_day=seen.astimezone(ZoneInfo("America/New_York")).date().isoformat()
        if seen.tzinfo is None or seen>at or item["eligibleAfter"]<=seen_day:
            raise ValueError("新增股票啟用時間不符")
        if item["symbol"] in symbols and macro["marketAsOf"]<item["eligibleAfter"]:
            raise ValueError("新增股票不得倒填過去訊號")
    return len(symbols)

@lru_cache(maxsize=1)
def saved_financial_observations():
    path=Path(__file__).resolve().parents[1]/"data/qqq-financial-observations-20261223.json"
    try:return json.loads(path.read_text())
    except (OSError,ValueError):return {}

def pool_rows(block, signal_available=True):
    pool=block.get("macro",{}).get("researchPool") or {}
    observed={s["symbol"]:s for s in block.get("stocks",[])}
    rows=[]
    status_names={"ok":"已取得可比財報","insufficient_quarterly_revenue":"可比季度不足",
                  "incomplete_financial_fields":"財報欄位不足","missing_sec_identity":"公司資料待核對"}
    items={m["symbol"]:m for m in pool.get("members",[])}
    if pool.get("selectionPolicy")==SELECTION_POLICY:
        for symbol in pool.get("latestQQQSymbols",[]):
            if symbol not in items:
                stock=observed.get(symbol) or {}
                items[symbol]={"symbol":symbol,"name":stock.get("name",symbol),
                    "sourceAsOf":pool.get("sourceAsOf"),"firstSeenAt":pool.get("verifiedAt"),
                    "eligibleAfter":None,"financialStatus":stock.get("financial",{}).get("financial_status"),"reasons":[]}
    if pool.get("selectionPolicy")==SELECTION_POLICY:
        items={k:v for k,v in items.items() if k in set(pool.get("latestQQQSymbols",[]))}
    for item in sorted(items.values(),key=lambda m:m["symbol"]):
        s=observed.get(item["symbol"])
        q=item.get("quote") or {}
        f=(s or {}).get("financial") or {}
        financial_source="正式發布資料" if s else "待取得"
        financial_cutoff=block["macro"].get("marketAsOf") if s else None
        if not s:
            saved=saved_financial_observations();observation=saved.get("securities",{}).get(item["symbol"])
            if (observation and saved.get("asOfClose", "9999")<=block["macro"].get("marketAsOf", "")
                    and (not item.get("cik") or str(item["cik"])==str(observation["cik"]))):
                f=observation["financial"]
                if not q:q=observation.get("quote") or {}
                financial_source="已核對保存財報・正式選股待驗證"
                financial_cutoff=saved["asOfClose"]
        e=(s or {}).get("evaluation") or {}
        state={}
        if s and e and f:
            from shared.candidates import candidate_status
            state=candidate_status(s,block["macro"],signal_available)
        reasons=list(dict.fromkeys((item.get("reasons") or [])+(e.get("reasons") or [])+(state.get("reasons") or [])))
        if not s and not reasons:reasons=["尚未取得本日正式驗證資料"]
        pct=lambda key:round(f[key]*100,2) if isinstance(f.get(key),(int,float)) else None
        rows.append({"代號":item["symbol"],"公司":item["name"],
            "狀態":("池外追蹤・不參與QQQ選股" if pool.get("selectionPolicy") and item["symbol"] not in pool.get("latestQQQSymbols",[])
                   else "已接入研究計算" if s else "追蹤中・資料待補"),
            "行情日":s["priceDate"] if s else q.get("priceDate"),
            "收盤":s["close"] if s else q.get("close"),
            "行情資料來源":"正式發布行情" if s else q.get("source","觀測行情・檢查中"),
            "可用交易日":s["features"]["history_sessions"] if s else q.get("history_sessions"),
            "財報狀態":status_names.get(item.get("financialStatus"),"待取得／核對"),
            "最早參與選股日期":item.get("eligibleAfter"),
            "選股結果":state.get("entry_label","資料待補"),
            "排名":(s or {}).get("researchRank",{}).get("rank") if (s or {}).get("researchRank") else None,
            "總分":round(s["researchRank"]["score"],2) if s and s.get("researchRank") else None,
            "基本面":"通過" if e.get("fundamental") else "未通過" if e else "待核對",
            "交易條件":"通過" if e.get("tradable") else "未通過" if e else "待核對",
            "TTM營收(USD)":f.get("revenue_ttm"),
            "P/S":(s or {}).get("features",{}).get("price_sales"),
            "估算市值(USD)":(s or {}).get("features",{}).get("market_cap_estimate"),
            "20日平均成交額(USD)":(s or {}).get("features",{}).get("dollar_volume"),
            "財報期末":f.get("latest_period"),
            "財報資料來源":financial_source,
            "財報核對截止":financial_cutoff,
            "營收TTM年增(%)":pct("revenue_growth"),
            "最新季營收年增(%)":pct("quarterly_growth"),
            "營益率(%)":pct("operating_margin"),
            "營業現金流率(%)":pct("cfo_margin"),
            "三份財報":state.get("three_report_status","待取得"),
            "資金狀態":state.get("funding",block["macro"].get("decision","unknown")),
            "原因":"｜".join(reasons),
            "首次納入追蹤":item["firstSeenAt"],"QQQ名單日期":item["sourceAsOf"]})
    return rows

def render_pool(st, block, signal_available=True):
    pool=block.get("macro",{}).get("researchPool") or {}
    if not pool:return
    count=len(CONTRACT["baselineSymbols"]["US"])+len(pool["members"])
    if pool.get("selectionPolicy")==SELECTION_POLICY:
        selected=set(pool["latestQQQSymbols"])
        observed=sum(s["symbol"] in selected for s in block["stocks"])
        st.caption(f"QQQ 研究池 {len(selected)} 檔・已接入行情／財報 {observed} 檔・另保留池外追蹤 {len(block['stocks'])-observed} 檔・名單日期 {pool.get('sourceAsOf','待確認')}")
    else:
        st.caption(f"舊聯集追蹤名冊 {count} 檔・尚未完成 QQQ 選股母體修正")
    if pool.get("sourceError"):st.caption("QQQ 名單來源待更新，保留原追蹤名單。")
    with st.expander("QQQ 完整成分股・選股結果與資料",expanded=True):
        st.caption("當期排名只接受 QQQ 股票成分；池外資料保留追蹤。名單首次觀測時間不視為歷史納入日期。")
        rows=pool_rows(block,signal_available)
        st.dataframe(rows,hide_index=True,use_container_width=True)
        if rows:
            import csv,io
            text=io.StringIO();writer=csv.DictWriter(text,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
            st.download_button("下載完整 QQQ 篩選資料 CSV",text.getvalue().encode("utf-8-sig"),
                               "QQQ_screening_"+str(block["macro"].get("marketAsOf",""))+".csv","text/csv")

SELECTION_POLICY = "qqq-current-v1"

def selection_allowed(stock, macro):
    pool=macro.get("researchPool") or {}
    if stock.get("market")!="US" or not pool.get("selectionPolicy"):
        return True  # Archived pre-migration publication, not QQQ validation.
    selected=pool.get("latestQQQSymbols")
    source,cutoff=pool.get("sourceAsOf"),macro.get("marketAsOf")
    if (pool.get("selectionPolicy")!=SELECTION_POLICY or not isinstance(selected,list)
            or not source or not cutoff or source>cutoff
            or (datetime.fromisoformat(cutoff)-datetime.fromisoformat(source)).days>7):
        return False
    member=next((m for m in pool.get("members",[]) if m["symbol"]==stock["symbol"]),None)
    return stock["symbol"] in selected and (not member or cutoff>=member["eligibleAfter"])

def enable_qqq_selection(pool, instant):
    selected=pool.get("latestQQQSymbols")
    if (not isinstance(selected,list) or not 95<=len(selected)<=120 or len(set(selected))!=len(selected)
            or not pool.get("sourceHash") or not pool.get("verifiedAt") or not pool.get("sourceAsOf")):
        raise ValueError("缺少已驗證完整QQQ名單；禁止推測股票池")
    version=pool_version(selected)
    if pool.get("universeVersion")!=version:
        previous=set(pool.get("selectionSymbols") or (list(CONTRACT["baselineSymbols"]["US"])+[m["symbol"] for m in pool.get("members",[])]))
        event={"observedAt":instant,"sourceAsOf":pool["sourceAsOf"],"sourceHash":pool["sourceHash"],
               "universeVersion":version,"added":sorted(set(selected)-previous),
               "removed":sorted(previous-set(selected)),"historicalEffectiveDate":None}
        pool["selectionHistory"]=(pool.get("selectionHistory",[])+[event])[-128:]
    pool["selectionSymbols"]=sorted(selected)
    pool.update(selectionPolicy=SELECTION_POLICY,universeVersion=version,
                selectionConfiguredAt=pool.get("selectionConfiguredAt") or instant,
                historicalMembershipVerified=False,selectionBasis="LIVE_OBSERVED_QQQ_NOT_HISTORICAL_MEMBERSHIP")
    return pool

def collectible_members(pool, day):
    """Plan acquisition before reservations or I/O; never fetch future signals."""
    if not pool:
        return []
    if pool.get("selectionPolicy"):
        source=pool.get("sourceAsOf")
        if (pool["selectionPolicy"]!=SELECTION_POLICY or not source or source>day
                or (datetime.fromisoformat(day)-datetime.fromisoformat(source)).days>7):
            return []
    selected=set(pool.get("latestQQQSymbols",[]))
    return sorted((m for m in pool.get("members",[])
                   if m.get("lastAttemptDay")!=day and m.get("eligibleAfter")
                   and m["eligibleAfter"]<=day
                   and (not pool.get("selectionPolicy") or m["symbol"] in selected)),
                  key=lambda m:(m["symbol"]!="ANT",m.get("inspectedAt", ""),-m.get("weight",0),m["symbol"]))
