"""Versioned, additive live membership; archived cohorts remain readable."""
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

def pool_rows(block):
    pool=block.get("macro",{}).get("researchPool") or {}
    observed={s["symbol"]:s for s in block.get("stocks",[])}
    rows=[]
    status_names={"ok":"已取得可比財報","insufficient_quarterly_revenue":"可比季度不足",
                  "incomplete_financial_fields":"財報欄位不足","missing_sec_identity":"公司資料待核對"}
    for item in pool.get("members",[]):
        s=observed.get(item["symbol"])
        q=item.get("quote") or {}
        rows.append({"代號":item["symbol"],"公司":item["name"],
            "狀態":"已接入研究計算" if s else "追蹤中・資料待補",
            "行情日":s["priceDate"] if s else q.get("priceDate"),
            "收盤":s["close"] if s else q.get("close"),
            "可用交易日":s["features"]["history_sessions"] if s else q.get("history_sessions"),
            "財報狀態":status_names.get(item.get("financialStatus"),"待取得／核對"),
            "最早參與選股日期":item["eligibleAfter"],
            "原因":"｜".join(item.get("reasons") or []),
            "首次納入追蹤":item["firstSeenAt"],"QQQ名單日期":item["sourceAsOf"]})
    return rows

def render_pool(st, block):
    pool=block.get("macro",{}).get("researchPool") or {}
    if not pool:return
    count=len(CONTRACT["baselineSymbols"]["US"])+len(pool["members"])
    st.caption(f"研究池 {count} 檔・已接入行情／財報計算 {len(block['stocks'])} 檔・QQQ 名單 {pool.get('sourceAsOf','待確認')}")
    if pool.get("sourceError"):st.caption("QQQ 名單來源待更新，保留原追蹤名單。")
    with st.expander("QQQ 新增股票追蹤與資料狀態",expanded=False):
        st.caption("保留原研究池；新增股票資料補齊後依既有標準判斷，不回填歷史交易。")
        st.dataframe(pool_rows(block),hide_index=True,use_container_width=True)
