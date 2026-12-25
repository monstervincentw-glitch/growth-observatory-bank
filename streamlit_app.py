import gzip
import json
from urllib.request import Request, urlopen
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from os import environ
from urllib.error import HTTPError
from importlib import reload
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st
from google_market_quotes import fetch_google_quotes

from bank_layout import (event_drawdown_chart, funding_dashboard, header, layout_style,
                         readable_table, sidebar_brand, status_line, strategy_comparison, trend_chart)
# Streamlit may keep imported helpers across an entry-point reload. Install the
# coordinated QQQ reader/validator revision together, once per server process.
import shared.pool_membership as _pool_helpers
if getattr(_pool_helpers, "_reader_revision", None) != "20261225-qqq-report-data-v3":
    import shared.validation as _research_validation
    import sheets_data as _sheets_reader
    import shared.candidates as _candidate_helpers
    import performance.three_report_view as _history_view
    reload(_pool_helpers)
    reload(_research_validation)
    reload(_sheets_reader)
    reload(_candidate_helpers)
    reload(_history_view)
    _pool_helpers._reader_revision = "20261225-qqq-report-data-v3"

from sheets_data import BASE, SnapshotReader, fetch_rows, read_gzip
from shared.validation import health
from shared.pool_check import render_checks
from shared.pool_membership import render_pool
from shared.candidates import DIVERGENCE, SCOPES, candidate_status, in_scope
from taiwan_fund_research import render as render_taiwan_fund_research
from performance_view import Reader as PerformanceReader, fetch as fetch_performance, overlay as overlay_performance
from performance.publication import decode as decode_performance
from performance.backtest_window import available_end_year, cohort_window
from performance.three_report_view import render as render_three_report_backtest

if 'revision' not in (render_three_report_backtest.__kwdefaults__ or {}):
    import performance.three_report_view as three_report_view
    render_three_report_backtest = reload(three_report_view).render

# Streamlit can reload this entry point while Python still holds old helpers.
if "fallback" not in (SnapshotReader.read.__kwdefaults__ or {}):
    import sheets_data
    import shared.validation
    health = reload(shared.validation).health
    SnapshotReader = reload(sheets_data).SnapshotReader

st.set_page_config(page_title="成長股觀測站｜銀行版", layout="wide", initial_sidebar_state="auto")

MARKETS = {"美股": "US", "台股": "TW"}
FACTORS = {"growth": "營收年增", "acceleration": "成長加速度", "operating": "營益率",
           "cashflow": "營業現金流率", "value": "同產業 P/S"}
PLANS = {"A": "買入持有", "B": "紅燈全部退出", "C": "紅燈減碼 50%", "D": "紅燈轉入防禦資產"}
WINDOWS = {"GFC": "2008 金融海嘯", "COVID": "2020 疫情", "2022": "2022 升息",
           "2025_tariff": "2025 關稅", "2026_AI": "2026 AI 回檔"}
PCT_ADVISOR = ["cumulative","cagr","mdd","worst_year_return","transaction_cost_initial_fraction",
               "strategy_return","window_mdd","drawdown"]

@st.cache_resource
def verified_research_reader():
    return SnapshotReader(environ.get("RESEARCH_CACHE_PATH", "/tmp/growth-bank-research/snapshot.json"))


@st.cache_data(ttl=90, show_spinner=False)
def snapshot(selection_revision="qqq-current-v1"):
    config_path = BASE / "data/sheets-url.txt"
    csv_url = environ.get("RESEARCH_SHEETS_URL") or (config_path.read_text().strip() if config_path.exists() else "")
    try:
        account = st.secrets.get("google_service_account")
    except FileNotFoundError:
        account = None
    entry, state = verified_research_reader().read(lambda: fetch_rows(csv_url, account),
        source="sheets", fallback=lambda: research_publication()["rows"])
    return entry["snapshot"] if entry else None, state

@st.cache_data(show_spinner=False)
def load_archive():
    return read_gzip("data/phase2-research.json.gz"), read_gzip("data/tracking-baseline.json.gz"), read_gzip("data/nav-monthly.json.gz")

def stamp(value):
    if not value:
        return "待核對"
    return datetime.fromisoformat(value.replace("Z","+00:00")).astimezone(ZoneInfo("Asia/Taipei")).strftime("%Y-%m-%d %H:%M")

def percent(value):
    return "—" if value is None or pd.isna(value) else f"{value:.2%}"

def number(value):
    return "—" if value is None else f"{value:,.2f}"

def table(records, *, label):
    readable_table(pd.DataFrame(records), label=label)

def csv_button(label, data, name, key=None):
    st.download_button(label, pd.DataFrame(data).to_csv(index=False).encode("utf-8-sig"), name,
        mime="text/csv", key=key, on_click="ignore")

def report_bytes(name):
    file = BASE / "reports" / (name + ".gz")
    compressed = file.read_bytes() if file.exists() else b"".join(part.read_bytes() for part in sorted(file.parent.glob(file.name + ".part*")))
    return gzip.decompress(compressed)

def report_file(label, name):
    st.download_button(label, report_bytes(name), name, on_click="ignore", key=name)

def funding_details(macro):
    with st.expander("總經數值、變動與資料版本"):
        vintage = macro.get("macro_vintage_date") or "待核對"
        st.caption(f"收盤 {macro['marketAsOf']} · 總經版本 {vintage} · 計算 {stamp(macro.get('calculatedAt'))}（台北時間）")
        rows = []
        for series, label, value, change in [
            ("FEDFUNDS","聯邦基金利率","fed_funds","fed_funds_90d_change"),
            ("DFII10","10 年實質殖利率","real_yield","real_yield_90d_change"),
            ("NFCI","芝加哥聯準銀行金融條件","financial_conditions","financial_conditions_90d_change"),
            ("CPIAUCSL","CPI 年增率／3 個月年化","cpi_yoy","cpi_3m_annualized")]:
            info = macro["seriesMeta"].get(series,{})
            rows.append({"細項":label,"數值":macro.get(value),"變動或年化":macro.get(change),
                         "觀測日期":info.get("observationDate"),"版本日期":info.get("vintageDate"),"來源":series})
        table(rows, label="資金溫度資料版本")
        estimates = macro.get("researchEstimates") or []
        if estimates:
            st.caption("通膨使用研究估算 ESTIMATED_INTERPOLATED；官方原始缺值保留，未套用至正式歷史回測。")
            table([{"序列": e["series"], "月份": e["date"][:7], "估算指數": e["value"],
                    "方法": e["method"], "季調": e["seasonalAdjustment"],
                    "取得時間": stamp(e["firstObservedAt"])} for e in estimates], label="通膨研究補值")
        st.caption("利率、金融條件、通膨各至多一分。最低分已達 2 則觸發，最高分低於 2 則未達門檻，其他為未知。")

def markets(market, block, signal_available, latest_quotes=None):
    """Forward-looking market watch; historical backtests remain separate."""
    if market == "US":
        render_pool(st, block, signal_available)
    stocks = block["stocks"]
    if market == "US":
        selected=set((block["macro"].get("researchPool") or {}).get("latestQQQSymbols",[]))
        if selected:
            outside=[stock for stock in stocks if stock["symbol"] not in selected]
            stocks=[stock for stock in stocks if stock["symbol"] in selected]
            if outside:
                with st.expander("池外舊股追蹤・不參與 QQQ 選股",expanded=False):
                    st.caption("這些標的不計入 QQQ 候選排行；既有持股仍可檢查出場條件。")
                    table([{"代號":stock["symbol"],"公司":stock["name"],"行情日":stock["priceDate"],
                            "追蹤原因":"｜".join(stock["evaluation"].get("reasons") or [])} for stock in outside],label="池外追蹤")
    quotes = (latest_quotes or {}).get("quotes", {})
    macro = block["macro"]
    funding = {"red": "紅燈", "non_red": "非紅燈", "unknown": "待確認"}.get(
        macro.get("decision"), "待確認")
    states = {stock["key"]: candidate_status(stock, macro, signal_available)
              for stock in stocks}

    # The global funding dashboard is always visible above every bank page.
    # This control only opens the diagnostic values without duplicating the cards.
    section = st.segmented_control(
        "市場觀測區塊", ["策略清單", "單檔圖表", "資金數據"],
        default="策略清單", key=f"market-section-{market}",
        label_visibility="collapsed",
    ) or "策略清單"
    if section == "資金數據":
        funding_details(macro)
        return

    scope_control, search_control, industry_control, order_control = st.columns(
        [1.4, 1.4, 1, 1], vertical_alignment="bottom")
    scope = scope_control.selectbox(
        "顯示範圍", SCOPES, key=f"market-view-v2-{market}")
    query = search_control.text_input(
        "搜尋代號、公司或產業", key=f"query-{market}").strip().casefold()
    industry = industry_control.selectbox(
        "產業", ["全部", *sorted({s["industry"] for s in stocks if s.get("industry")})],
        key=f"industry-{market}")
    order = order_control.selectbox(
        "排序", ["研究排名", "營收成長", "126 日回撤"], key=f"sort-{market}")

    def visible(stock):
        scope_ok = in_scope(stock, states[stock["key"]], scope, signal_available)
        return (scope_ok and (industry == "全部" or stock.get("industry") == industry)
                and query in " ".join(str(stock.get(k) or "")
                for k in ("symbol", "name", "industry")).casefold())

    selected_stocks = list(filter(visible, stocks))
    selected_stocks.sort(
        key=lambda s: (s["researchRank"]["rank"] if s["researchRank"] else 10000,
                       s["symbol"]))
    if order != "研究排名":
        field = ("financial", "revenue_growth") if order == "營收成長" else ("features", "drawdown_126")
        def sort_key(stock):
            value = stock[field[0]].get(field[1])
            return (value is None, 0 if value is None else
                    (-value if order == "營收成長" else value))
        selected_stocks.sort(key=sort_key)

    if not selected_stocks:
        st.info("這個檢視目前沒有符合篩選條件的股票。")
        funding_details(macro)
        return

    rows = []
    for stock in selected_stocks:
        rank = stock["researchRank"] or {}
        f = stock["financial"]
        e = stock["evaluation"]
        state = states[stock["key"]]
        quote = quotes.get(stock["symbol"], {})
        price = quote if quote.get("priceDate", "") >= stock["priceDate"] else stock
        rows.append({
            "排名": rank.get("rank"), "代號": stock["symbol"], "公司": stock["name"],
            "產業": stock.get("industry"), "總分": round(rank["score"], 2) if rank else None,
            "收盤": price["close"], "行情日": price["priceDate"],
            "TTM 營收年增": percent(f.get("revenue_growth")),
            "進場檢查": state["entry_label"],
            "持股出場檢查": state["exit_label"],
            "背離研究": "符合背離觀察" if state["divergence_research"] else "—",
            "資金狀態": funding,
            "單季營收年增": percent(f.get("quarterly_growth")),
            "營益率": percent(f.get("operating_margin")),
            "營業現金流率": percent(f.get("cfo_margin")),
            "P/S": stock["features"].get("price_sales"),
            "財報期": f.get("latest_period"),
            "實際取得財報時間": stamp(stock.get("financialObservedAt")),
            "資料品質": ("待核對" if stock.get("sourceError") or not stock["integrity"]
                       else "最新行情／財報已取得"),
            "檢查原因": "｜".join(state["reasons"]) or "目前未觸發共通出場檢查條件",
        })

    base_cols = ["排名", "代號", "公司", "產業", "總分", "收盤", "行情日", "TTM 營收年增"]
    if scope == DIVERGENCE:
        main_columns = base_cols + ["背離研究", "資金狀態"]
    else:
        main_columns = base_cols + ["進場檢查", "持股出場檢查"]
    detail_columns = [
        "代號", "單季營收年增", "營益率", "營業現金流率", "P/S",
        "財報期", "實際取得財報時間", "資料品質", "檢查原因",
    ]
    if section == "策略清單":
        page_size = 10
        page_key = f"stocks-page-{market}"
        start = min(st.session_state.get(page_key, 0),
                    (len(rows) - 1) // page_size * page_size)
        with st.container(horizontal=True, gap="small", vertical_alignment="center"):
            st.subheader(scope, anchor=False)
            st.write(f"{start + 1}–{min(start + page_size, len(rows))} ／ {len(rows)} 檔 · 每頁 10 檔")
            if len(rows) > page_size:
                st.button("上一頁", key=f"stocks-prev-{market}", disabled=start == 0,
                          on_click=st.session_state.__setitem__,
                          args=(page_key, max(0, start - page_size)))
                st.button("下一頁", key=f"stocks-next-{market}",
                          disabled=start + page_size >= len(rows),
                          on_click=st.session_state.__setitem__,
                          args=(page_key, start + page_size))
        visible_rows = pd.DataFrame(rows[start:start + page_size])
        # Keep the essential decision columns compact; original full fields
        # remain available in the detail expander and complete CSV export.
        summary_columns = (["排名", "代號", "公司", "總分", "收盤", "TTM 營收年增"]
                           + (["背離研究", "資金狀態"] if scope == DIVERGENCE
                              else ["進場檢查", "持股出場檢查"]))
        readable_table(visible_rows[summary_columns], label="即時市場觀測", layout="market")
        with st.expander("本頁完整行情、產業與財報檢查明細"):
            readable_table(visible_rows[list(dict.fromkeys(main_columns + detail_columns))],
                           label="即時市場觀測完整明細")
        csv_button("匯出全部篩選結果 CSV", rows, f"{market}-market-watch.csv", f"export-{market}")
        return

    stock = st.selectbox(
        "查看單檔分數、財報與行情", selected_stocks,
        format_func=lambda x: f"{x['symbol']} · {x['name']}",
        key=f"detail-{market}")
    f = stock["financial"]
    rank = stock["researchRank"]
    if rank:
        st.write(f"**#{rank['rank']}　{rank['score']:.2f} 分** · "
                 f"同業 {rank['detail']['industrySize']} 檔")

    # Keep the chart at the beginning of the single-stock workspace.
    if stock["history"]:
        history = pd.DataFrame(stock["history"]).rename(columns={"close": "調整收盤"})
        history["date"] = pd.to_datetime(history["date"])
        trend_chart(history.rename(columns={"date": "日期"}), "日期",
                    ["調整收盤"], ylabel="調整收盤", height=285)
    else:
        st.info("目前沒有可供繪製的歷史行情，請查看資料取得狀態。")

    state = states[stock["key"]]
    st.write(f"**進場條件：** {state['entry_label']}　"
             f"**持股出場檢查：** {state['exit_label']}")
    technical = stock["features"]
    with st.expander("評分因子、資料版本與完整風險說明", expanded=False):
        st.caption(f"財報期 {f.get('latest_period') or '待核對'} · "
                   f"首次／最近取得 {stamp(stock.get('financialObservedAt'))} · "
                   f"行情來源 {stock.get('priceSource') or '待核對'}")
        if state["reasons"]:
            st.caption("｜".join(state["reasons"]))
        st.caption(f"126 日回撤 {percent(technical.get('drawdown_126'))} · "
                   f"63 日相對報酬 {percent(technical.get('relative_63'))} · "
                   f"可用交易日 {technical.get('history_sessions','—')}")
        if rank:
            table([{
                "因子": FACTORS[p["key"]],
                "原始值": number(p["value"]) if p["key"] == "value" else percent(p["value"]),
                "百分位": percent(p["percentile"]), "權重": percent(p["weight"]),
                "貢獻分": round(p["weight"] * p["percentile"] * 100, 2),
            } for p in rank["detail"]["parts"]], label="單檔評分")
        st.caption("出場檢查只涵蓋最新財報與共通資金規則；"
                   "個股相對實際進場時的成長及營益率變化，需要持股紀錄才能完整判定。")

def market_picker(column, *, label_visibility="visible"):
    return MARKETS[column.segmented_control("市場", list(MARKETS), default="美股", key="bank-market",
                                            label_visibility=label_visibility) or "美股"]


def fetch_bank_json(branch, path, limit=2_000_000, cache_key=None):
    base = "https://raw.githubusercontent.com/monstervincentw-glitch/growth-observatory-bank/"
    # Match the app cache window so a GitHub CDN entry from a prior run cannot linger.
    request = Request(f"{base}{branch}/{path}?v={cache_key or int(datetime.now().timestamp())//90}")
    with urlopen(request, timeout=15) as response:
        raw = response.read(limit+1)
    if len(raw)>limit:
        raise ValueError("銀行版資料超過大小限制")
    return json.loads(raw)


@st.cache_data(ttl=90, show_spinner=False)
def research_publication():
    metadata = fetch_bank_json("research-data", "attempt.json", 262_144)
    batch_id = metadata["batch"]
    release = fetch_bank_json("research-data", "release.json", cache_key=batch_id)
    if release["rows"][1][0] != batch_id:
        raise ValueError("GitHub 靜態狀態與研究批次尚未一致")
    return release


@st.cache_data(ttl=90, show_spinner=False)
def performance_revision():
    repo = "https://api.github.com/repos/monstervincentw-glitch/growth-observatory-bank"
    try:
        url = f"{repo}/git/ref/heads/performance-data?v={int(datetime.now().timestamp())//90}"
        with urlopen(Request(url), timeout=5) as response:
            sha = json.load(response)["object"]["sha"]
        if len(sha) == 40 and all(c in "0123456789abcdef" for c in sha):
            return sha
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return "performance-data"


def fetch_published(path):
    return fetch_bank_json(performance_revision(),path)


@st.cache_data(ttl=90, show_spinner=False)
def market_prices(market):
    # Google acquisition is independent of GitHub Actions; keep the newer fallback.
    candidates = []
    try:
        candidates.append(fetch_google_quotes(market))
    except (OSError, ValueError, TypeError, KeyError):
        pass
    try:
        payload=fetch_bank_json("research-data",f"market-prices/{market}/latest.json",200_000)
        if (payload["schema"]==1 and payload["market"]==market
                and payload["status"] in ("PRICES_VERIFIED","PARTIAL_PRICES")
                and all(row["priceDate"]==payload["day"]
                        and isinstance(row["close"],(int,float)) and row["close"]>0
                        for row in payload["quotes"].values())):
            candidates.append(payload)
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return max(candidates, key=lambda item:item["day"], default=None)


@st.cache_data(ttl=90, show_spinner=False)
def conditional_marks(market):
    try:
        result=fetch_published(f"primary-marks/{market}/latest.json")
        if result["schema"]==1 and result["market"]==market and result["status"]=="CONDITIONAL_FIXED_HOLDINGS":
            return result
    except (OSError, ValueError, TypeError, KeyError):
        return None


@st.cache_data(ttl=90, show_spinner=False)
def reconstructed_tw_strategy():
    """Not official verified performance: retrospective fiscal numeric vintages."""
    try:
        release=fetch_bank_json("research-data","reconstructed-primary/TW/release.json")
        expected={f"TW_{year}_{plan}" for year in range(2016,2027) for plan in "AB"}
        if (release.get("schema")!=1 or release.get("market")!="TW" or
                release.get("status")!="RECONSTRUCTED_TRADES_NUMERIC_VINTAGE_PENDING" or
                release.get("verifiedOfficialTradingPerformance") is not False or
                release.get("historicalVendorValuesAtOriginalCloseVerified") is not False or
                release.get("officialReportUploadTimesVerified") is not True or
                release.get("anchor")!="2026-11-04" or release.get("through")!="2026-11-16" or
                set(release.get("curves",{}))!=expected or
                set(release.get("latest",{}))!=expected or
                {(r["year"],r["variant"]) for r in release["summary"]}!=
                {(year,plan) for year in range(2016,2027) for plan in "AB"}):
            return None
        return release
    except (OSError,ValueError,KeyError,TypeError):
        return None


@st.cache_data(ttl=90, show_spinner=False)
def conditional_nav_curve(market):
    """Post-seal fixed-position values: never treated as verified trade P&L."""
    try:
        doc=fetch_published(f"primary-marks/{market}/curve.json")
        years=range(2006 if market=="US" else 2016,2027)
        expected={f"{market}_{year}_{plan}" for year in years for plan in "AB"}
        if (doc.get("schema")!=1 or doc.get("market")!=market or
            doc.get("status")!="CONDITIONAL_FIXED_HOLDINGS" or
            doc.get("noPostAnchorTrading") is not True or
            doc.get("tradingReplayVerified") is not False or
            set(doc.get("curves",{}))!=expected or
            set(doc.get("latest",{}))!=expected or
            doc.get("accountCount")!=len(expected)):
            return None
        for name,points in doc["curves"].items():
            if (len(points)<2 or points[0][0]!=doc["anchor"] or points[-1][0]!=doc["through"] or
                any(len(p)!=2 or not isinstance(p[1],(float,int)) or p[1]<=0 for p in points) or
                [p[0] for p in points]!=sorted({p[0] for p in points})):
                return None
        return doc
    except (OSError, ValueError, TypeError, KeyError):
        return None


@st.cache_data(ttl=90, show_spinner=False)
def performance_status():
    try:
        payload = fetch_published('status.json')
        if payload.get('schema') != 1 or set(payload['results']) != {'ETF','US','TW'}:
            raise ValueError('績效狀態格式錯誤')
        return payload['results']
    except (OSError, ValueError, TypeError, KeyError):
        return {}


@st.cache_data(ttl=90, show_spinner=False)
def primary_performance(market):
    try:
        release = fetch_published(f'primary/{market}/release.json')
        keys = {(row['year'],row['variant']) for row in release['summary']}
        years = range(2006 if market == 'US' else 2016, 2027)
        if (release.get('schema') != 1 or release['market'] != market or
                keys != {(year,plan) for year in years for plan in 'AB'} or
                len(keys) != len(release['summary']) or
                any(row['through'] != release['through'] for row in release['summary'])):
            raise ValueError('主策略績效批次不完整')
        return release
    except (OSError, ValueError, TypeError, KeyError):
        return None


def backtest(research, nav):
    market = market_picker(st)
    if market == "US":
        render_three_report_backtest(st, trend_chart, table, legacy_backtest, revision=performance_revision())
        return
    with st.container(horizontal=True, gap="small", vertical_alignment="bottom"):
        rows = research[market.lower()]
        live = primary_performance(market)
        latest_year = available_end_year(nav, market, live)
        year = st.selectbox("歷史淨值起始年",
                            [r["start_year"] for r in reversed(rows) if r["start_year"] <= latest_year],
                            key=f"curve-{market}", width=152)
        end_options = list(range(latest_year, year - 1, -1))
        end_key = f"curve-end-{market}"
        if end_key in st.session_state and st.session_state[end_key] not in end_options:
            st.session_state[end_key] = end_options[0]
        end_year = st.selectbox("歷史淨值結束年", end_options,
                                key=end_key, width=152)
    if live:
        summary = {(r["year"], r["variant"]): r for r in live["summary"]}
        rows = [r | {f"{plan}_{field}": summary[r["start_year"], plan][field]
                     for plan in "AB" for field in ("cumulative", "cagr", "max_drawdown")}
                for r in rows]

    if market == "TW":
        filled=performance_status().get('TW',{}).get('numericEvidenceProgress',{})
        if filled:
            st.success(f"台股 80 檔財報存在與官方公告時間：驗證通過。"
                       f"官方累計營收／營業利益 {filled['reusedOfficialYtdFields']} 項數值比對：驗證通過。")
            st.caption(f"台積電 Q2／Q3：另有 {filled['newRawFacts']} 項原始數值及 "
                       f"{filled['newStrategyFields']} 項策略欄位核對通過。")
        st.caption("歷史研究限制：早期財報可得日採估計，部分歷史數值由事後資料重建。")
    section = st.segmented_control(
        "回測內容區塊", ["淨值總覽", "歷年績效", "歷史研究"],
        default="淨值總覽", key="bank-backtest-section",
        label_visibility="collapsed",
    ) or "淨值總覽"

    if section == "淨值總覽":
        st.subheader(f"A／B 歷史淨值 · {year}～{end_year}")
        curve, period, through = cohort_window(nav, live, market, year, end_year)
        trend_chart(curve, "日期", ["A", "B"], ylabel="淨值倍數", height=305)
        selected = next(r for r in rows if r["start_year"] == year)
        full_period = end_year == latest_year
        metrics = st.columns(4, gap="small")
        metrics[0].metric("A 區間累積報酬", percent(period["A"]["cumulative"]))
        metrics[1].metric("B 區間累積報酬", percent(period["B"]["cumulative"]))
        for i, plan in enumerate("AB"):
            mdd = (selected[f"{plan}_max_drawdown"] if full_period
                   else period[plan]["sampled_drawdown"])
            metrics[i + 2].metric(f"{plan} " + ("最大回撤" if full_period else "月末取樣最大回撤"),
                                  percent(mdd))
        st.caption(f"起跑 {year} 年 · 結束 {end_year} 年 · 實際淨值截至 {through}。"
                   " 區間報酬以起跑本金 1 計算。"
                   + ("" if full_period else " 過去年度回撤依月末淨值取樣，可能低於逐日最大回撤。"))
        if live and full_period:
            for plan in "AB":
                info = live["latest"][f"{market}_{year}_{plan}"]
                with st.expander(f"{plan} 版最新模擬持倉與交易"):
                    if info["positions"]:
                        table(info["positions"], label=f"{plan} 版模擬持倉")
                    if info["orders"]:
                        table(info["orders"], label=f"{plan} 版模擬交易")
        if market == "US":
            st.caption("早期美股信用利差代理及財報發布時點有限制；詳見「歷年績效」。")
        return

    if section == "歷史研究":
        legacy_backtest(market)
        return

    st.subheader(f"歷年回測比較 · 截至 {end_year} 年")
    st.caption("各起始年獨立投入本金 1，統一比較至所選結束年。"
               + ("" if end_year == latest_year else " 回撤依月末淨值取樣，可能低於逐日最大回撤。"))
    marks = ((data or {}).get("markets", {}).get(market, {}).get("marks", {}).get(str(year))
             if end_year == latest_year else None)
    estimate = conditional_marks(market) if end_year == latest_year else None
    if estimate and str(year) in estimate["years"] and (not marks or estimate["through"] >= marks["date"]):
        marks = {"date": estimate["through"], "portfolios": estimate["years"][str(year)]}
    # Once strategy trading has caught up, do not show the old fixed-holdings
    # mark as a second, conflicting performance figure.
    if live and estimate and live["through"]>=estimate["through"]:
        marks = None
    if marks:
        selected = next(row for row in rows if row["start_year"] == year)
        block = []
        for row in marks["portfolios"]:
            variant = row["variant"]
            original = (selected[f"{variant}_cumulative"] + 1) * (100_000 if market == "US" else 3_000_000)
            block.append({"方案": variant, "持倉估值": number(row["value"]),
                          "相對封存日變動": percent(row["value"] / original - 1)})
        st.caption(f"條件式持倉估值 {marks['date']} · 策略回測 2026-11-04 · 封存持股與現金固定")
        table(block, label="封存持股最新估值")
    status = performance_status().get(market, {})
    if status.get("status") == "WAITING_FOR_CONTINUITY":
        st.warning(f"主策略交易績效待銜接 · 結算 {status['through']} · 研究 {status['requested']}")
    if market == "US":
        st.info("2006 起跑可同時參考發布時點延後情境。早期金融條件採信用利差代理，存在發布時點限制。")
        with st.expander("2006 發布時點敏感度"):
            table([{**r, "cumulative": percent(r["cumulative"]),
                    "cagr": percent(r["cagr"]), "max_drawdown": percent(r["max_drawdown"])}
                   for r in research["usDelay"]], label="2006 發布時點敏感度")
    comparison = []
    for r in rows:
        inception = r["start_year"]
        if inception > end_year:
            continue
        _, period, actual = cohort_window(nav, live, market, inception, end_year)
        item = {"起始年": inception, "資料截至": actual,
                "A 區間報酬": percent(period["A"]["cumulative"]),
                "B 區間報酬": percent(period["B"]["cumulative"])}
        for plan in "AB":
            dd = (r[f"{plan}_max_drawdown"] if end_year == latest_year
                  else period[plan]["sampled_drawdown"])
            label = f"{plan} 最大回撤" + ("" if end_year == latest_year else "（月末取樣）")
            item[label] = percent(dd)
        comparison.append(item)
    table(comparison, label=f"各起始年截至 {end_year} 年的回測比較")
    with st.expander("匯出回測資料"):
        curve, _, _ = cohort_window(nav, live, market, year, end_year)
        csv_button("匯出所選區間淨值", curve,
                   f"{market}-{year}-to-{end_year}-nav.csv", f"nav-{market}")
        csv_button("匯出所選結束年比較 CSV", comparison,
                   f"{market}-through-{end_year}-comparison.csv", f"window-compare-{market}")
        report_file("原始全期間回測比較 CSV", "us-ab.csv" if market == "US" else "tw-ab-research.csv")
        if market == "US":
            report_file("2006 發布時點敏感度 CSV", "us-2006-release-delay.csv")

def legacy_backtest(market):
    if market == "US":
        st.warning("舊股票池研究封存：尚未以各歷史日期的 QQQ 成分股重新驗證。")
    with st.expander("歷史研究存檔、比較基準與逐筆出場"):
        old = read_gzip("data/legacy-research.json.gz")
        basis = st.selectbox("美股回測版本",["拆股尺度修正版","同條件原算法"]) if market=="US" else None
        key = "usOriginal" if basis=="同條件原算法" else market.lower()
        st.caption("封存研究使用當代研究樣本，有存活者與選樣偏誤。美股同條件原算法保留拆股尺度限制。台股早期財報不足組只列資料品質。")
        table([{"起始年":r["cohort_year"],"主策略累積":percent(None if r.get("partial") else r["primary_total_return"]),
            "背離長抱累積":percent(None if r.get("partial") else r["buy_hold_total_return"]),
            "主策略最大回撤":percent(None if r.get("partial") else r["primary_max_drawdown"]),
            "背離長抱最大回撤":percent(None if r.get("partial") else r["buy_hold_max_drawdown"]),
            "資料判讀":r["coverage_note"]} for r in old[key]], label="歷史研究比較")
        table([{"代號":r["symbol"],"訊號日":r["signalDate"],"成交日":r["exitDate"],
            "淨報酬":percent(r["returnNet"]),"出場原因":r["reason"],"總經版本":r["macroVintage"]}
            for r in old["exitExamples"] if r["market"]==market], label="逐筆出場")
        if market=="US":
            benchmark=pd.read_csv(BytesIO(report_bytes("us-primary-vs-qqq-2006-2026.csv")))
            st.subheader("美股主策略與 QQQ")
            trend_chart(benchmark.rename(columns={"year": "起始年", "total_return": "主策略", "qqq_return": "QQQ"}),
                        "起始年", ["主策略", "QQQ"], ylabel="累積報酬", value_format=".0%", year_axis=True)
            st.caption("各點為不同年度獨立起跑至共同終點的累積報酬。")
            report_file("主策略與 QQQ 比較 CSV","us-primary-vs-qqq-2006-2026.csv")
            report_file("資金紅燈全清比較 CSV","funding-exit-comparison-2016-2026.csv")
            report_file("資金紅燈出場事件 CSV","funding-exit-events-2016-2026.csv")
        for label,name in [("完整互動回測報告 HTML","growth-backtest-2016-2026.html"),
            ("歷年比較 CSV","comparison-summary-2016-2026.csv"),("逐筆出場稽核 CSV","exit-audits-2016-2026.csv"),
            ("出場案例證據 JSON","exit-examples-evidence.json"),("舊報告對照 CSV","prior-run-reconciliation.csv")]:
            report_file(label,name)

def tracking(snapshot_data, baseline):
    with st.container(horizontal=True, gap="small", vertical_alignment="bottom"):
        market = market_picker(st)
        year = st.selectbox(
            "策略起始年",
            sorted({p["year"] for p in baseline[market]}, reverse=True),
            key=f"mark-{market}", width=152,
        )
    block = snapshot_data["markets"][market]
    marks = block["marks"].get(str(year))
    estimate = conditional_marks(market)
    if estimate and str(year) in estimate["years"] and (not marks or estimate["through"] >= marks["date"]):
        marks = {"date": estimate["through"], "portfolios": estimate["years"][str(year)]}
    st.info(f"最後完整模擬 {baseline['date']}。靜態估值日 {marks['date'] if marks else '待核對'}。封存後採相同還原價格序列，部位與現金固定。")
    plans = []
    for p in [row for row in baseline[market] if row["year"] == year]:
        mark = next((r for r in marks["portfolios"] if r["variant"] == p["variant"]), None) if marks else None
        core = sum(x["role"] == "core" for x in p["positions"])
        plans.append({"方案": p["variant"], "封存淨值": number(p["nav"]),
                      "靜態估值": number(mark["value"] if mark else None),
                      "封存後變動": percent(mark["value"] / p["nav"] - 1 if mark else None),
                      "封存現金": number(p["cash"]), "核心": core,
                      "額外": len(p["positions"]) - core, "封存成本": number(p["cost"])})
    section = st.segmented_control(
        "策略模擬區塊", ["估值總覽", "模擬持倉"],
        default="估值總覽", key="bank-tracking-section",
        label_visibility="collapsed",
    ) or "估值總覽"
    if section == "估值總覽":
        st.subheader("策略估值")
        table(plans, label="策略估值")
        csv_button("匯出策略估值 CSV", plans, f"{market}-{year}-tracking.csv", f"track-{market}")
    else:
        st.subheader("A／B 模擬部位")
        for p in [row for row in baseline[market] if row["year"] == year]:
            mark = next((r for r in marks["portfolios"] if r["variant"] == p["variant"]), None) if marks else None
            with st.expander(f"{p['variant']} 版核心／額外模擬部位", expanded=p["variant"] == "A"):
                marked = {x["symbol"]: x["markedValue"] for x in mark["positions"]} if mark else {}
                table([{"代號": x["symbol"], "分類": "核心" if x["role"] == "core" else "額外",
                        "封存市值": number(x["value"]),
                        "靜態市值": number(marked.get(x["symbol"]))}
                       for x in p["positions"]], label=f"{p['variant']} 版模擬部位")
    st.caption(f"最近訊號計算 {stamp(block['signalAt'])} · {('USD' if market == 'US' else 'TWD')}")
@st.cache_resource
def performance_reader():
    return PerformanceReader(environ.get("PERFORMANCE_CACHE_PATH", "/tmp/growth-bank-performance-vgt/release.json"))


@st.cache_data(ttl=90, show_spinner=False)
def advisor_performance():
    live, error = performance_reader().refresh(lambda: fetch_published('etf/release.json'))
    if live:
        return live, error, "GitHub 正式績效"
    book = environ.get("PERFORMANCE_SHEETS_ID")
    try:
        account = st.secrets.get("performance_google_service_account")
    except FileNotFoundError:
        account = None
    if book and account:
        data, warning = performance_reader().refresh(lambda: fetch_performance(book, account))
        if data:
            return data, warning, "Google Sheets"
    else:
        warning = error
    try:
        rows = json.loads((BASE / "data/etf-verified-release.json").read_text())
        return decode_performance(rows), warning, "已驗證績效批次"
    except (OSError, ValueError, TypeError, KeyError):
        return None, warning or "ETF 績效批次讀取失敗，顯示原封存。", None


def advisor(research, research_close=None):
    current, performance_error, performance_source = advisor_performance()
    research = overlay_performance(research, current)
    products = sorted({x["symbol"] for x in research["advisor"]})
    with st.container(horizontal=True, gap="small", vertical_alignment="bottom"):
        product = st.selectbox("研究商品", products, index=products.index("QQQ"), width=132)
        candidates = [r for r in research["advisor"] if r["symbol"] == product]
        years = sorted({r["start_year"] for r in candidates})
        cohort = st.selectbox("投資起始年", years, key=f"advisor-year-{product}", width=138)
    selected = [r for r in candidates if r["start_year"] == cohort]
    section = st.segmented_control(
        "顧問研究區塊", ["績效比較", "市場事件", "台幣模擬"],
        default="績效比較", key="bank-advisor-section",
        label_visibility="collapsed",
    ) or "績效比較"

    if section == "績效比較":
        comparison = pd.DataFrame(selected).rename(columns={
            "variant": "方案", "cumulative": "累積報酬", "cagr": "CAGR", "mdd": "最大回撤"
        })
        st.subheader("A／B／C／D 績效比較")
        strategy_comparison(comparison, {code: f"{code} {name}" for code, name in PLANS.items()})
        cutoff = selected[0].get("through", "2026-11-04")
        if cutoff == "2026-11-04":
            st.caption("顧問績效封存至 2026-11-04。早期信用利差代理與發布時點存在限制。共同基金採可得淨值。")
        else:
            st.caption(f"ETF 績效截止 {cutoff} · {performance_source} · {current['batch']} · 更新 {stamp(current['calculated_at'])}")
            age = (datetime.now(ZoneInfo("America/New_York")).date() - datetime.fromisoformat(cutoff).date()).days
            if age > 4 or (research_close and cutoff < research_close):
                st.warning("STALE_DATA｜ETF 績效日期落後，顯示最後驗證批次。")
        if cutoff != "2026-11-04":
            status = performance_status().get("ETF", {})
            if status.get("status") in ("PARTIAL_DATA", "SOURCE_ERROR", "VALIDATION_FAILED"):
                st.warning(f"{status['status']}｜ETF 更新未通過，顯示最後驗證績效。")
        if performance_error:
            st.warning(performance_error)
        with st.expander("各策略明細"):
            table([{"方案": r["variant"] + " " + PLANS[r["variant"]],
                    "累積": percent(r["cumulative"]), "CAGR": percent(r["cagr"]),
                    "最大回撤": percent(r["mdd"]), "最差年度": r["worst_year"],
                    "最差年報酬": percent(r["worst_year_return"]),
                    "高點至回本（天）": r["peak_to_recovery_calendar_days"],
                    "成本／初始資金": percent(r["transaction_cost_initial_fraction"]),
                    "買入次數": r["buy_count"], "賣出次數": r["sell_count"]}
                   for r in selected], label="各策略明細")
        return

    if section == "市場事件":
        st.subheader("市場事件回撤")
        event = st.segmented_control(
            "事件回撤比較", list(WINDOWS), format_func=WINDOWS.get,
            default="GFC", key="advisor-event",
        ) or "GFC"
        events = [r for r in research["windows"] if
                  r["symbol"] == product and r["start_year"] == cohort
                  and str(r["window"]) == str(event)]
        if product == "VGT":
            events = [r for row in selected for r in row.get("stress_windows", [])
                      if str(r["window"]) == str(event)]
        if events:
            event_drawdown_chart(pd.DataFrame(events), "variant", "window_mdd", WINDOWS[event])
            table([{"方案": r["variant"] + " " + PLANS[r["variant"]],
                    "起日": r["first"], "迄日": r["last"],
                    "部分區間": r["partial"], "事件報酬": percent(r["strategy_return"]),
                    "最大回撤": percent(r["window_mdd"]), "紅燈交易日": r["red_sessions"]}
                   for r in events], label="ETF／基金事件回撤")
        else:
            st.caption("此起跑年度在該事件沒有研究區間。")
        return

    st.subheader("新台幣 1,000 萬元模擬組合")
    st.caption("2006 年起投，SPY 40%、QQQ 20%、AGG 30%、IEF 10%，計入匯率。")
    options = list(dict.fromkeys(r["window"] for r in research["example"]))
    example = st.selectbox(
        "台幣組合市場事件", options,
        format_func=lambda x: WINDOWS.get(str(x), str(x)),
    )
    example_rows = [r for r in research["example"] if r["window"] == example]
    if example_rows:
        event_drawdown_chart(
            pd.DataFrame(example_rows), "variant", "drawdown",
            WINDOWS.get(str(example), str(example)),
            value_label="模擬組合最大回撤",
        )
    table([{"方案": r["variant"] + " " + PLANS[r["variant"]],
            "高點日": r["peak_date"], "高點淨值": number(r["peak_twd"]),
            "低點日": r["trough_date"], "低點淨值": number(r["trough_twd"]),
            "虧損": number(r["loss_twd"]), "回撤": percent(r["drawdown"]),
            "同額虧損": number(-r["drawdown"] * 10_000_000),
            "回本日": r["recovery_date"],
            "低點至回本（日）": r["days_trough_to_recovery"]}
           for r in example_rows], label="台幣模擬組合事件回撤")
    with st.expander("下載顧問研究 CSV"):
        for label, name in [
            ("各商品／年度完整 CSV", "advisor-by-year.csv"),
            ("事件比較 CSV", "advisor-events.csv"),
            ("事件模擬成交與成本 CSV", "advisor-event-fills.csv"),
            ("台幣組合事件 CSV", "advisor-twd-events.csv"),
        ]:
            report_file(label, name)
@st.cache_data(ttl=90, show_spinner=False)
def runner_attempts():
    try:
        try:
            attempts=fetch_bank_json("research-data","attempts.json",262_144)
        except HTTPError as error:
            if error.code != 404:
                raise
            attempt=fetch_bank_json("research-data","attempt.json",262_144)
            attempts={attempt["market"]:attempt}
        for market, record in attempts.items():
            if market not in ("US", "TW") or record["market"] != market or record["status"] not in ("published", "same_close", "failed", "quotes_only"):
                raise ValueError("更新紀錄格式錯誤")
            if datetime.fromisoformat(record["at"]).tzinfo is None:
                raise ValueError("更新紀錄時間缺少時區")
        return attempts, None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}, "更新紀錄無法驗證"


@st.cache_data(ttl=90, show_spinner=False)
def sheets_pipeline_status():
    config_path = BASE / "data/sheets-url.txt"
    url = environ.get("RESEARCH_SHEETS_URL") or config_path.read_text().strip()
    try:
        rows = fetch_rows(url)
        from sheets_data import parse_envelope
        entry = parse_envelope(rows)
        return entry["batch"], entry["checksum"], None
    except Exception as error:
        return None, None, str(error)[:200]


def update_status(state, quote=None, block=None, signal_available=False):
    """Keep public market health concise; put diagnostics behind an expander."""
    summaries = []
    for market, info in state["markets"].items():
        label = "美股" if market == "US" else "台股"
        errors = info.get("errors") or []
        last_date = info.get("date") or "待核對"
        if info.get("reason"):
            count = sum(e.get("code") == "MISSING_FILING_EVIDENCE" for e in errors)
            if count:
                summaries.append(f"{label}資料待驗證（{count} 檔財報），沿用上一個已驗證策略批次。")
            elif info.get("marketWide"):
                summaries.append(f"{label}資料待驗證；沿用 {last_date}")
            else:
                summaries.append(f"{label}資料待驗證；沿用 {last_date}")
    sheet_batch, sheet_checksum, sync_error = sheets_pipeline_status()
    with st.expander("資料更新狀態與錯誤明細", expanded=False):
        if data:
            render_checks(st, data)
        if summaries:
            st.caption("⚠️ " + "｜".join(summaries))
        if sync_error:
            st.caption("⚠️ Sheets 同步查核失敗：" + sync_error)
        elif sheet_batch != state.get("batch") or sheet_checksum != state.get("checksum"):
            st.caption("⚠️ Sheets 尚未同步目前顯示批次；網站沿用通過檢查的批次。")
        st.caption(f"資料來源 {source} · 研究批次 {batch}")
        if data:
            st.caption(f"歷史回測封存 {data['historyThrough']}")
        else:
            st.warning("全球資金溫度資料目前無法驗證，請勿將未知狀態視為未觸發。")
        if block:
            macro = block["macro"]
            states = {stock["key"]: candidate_status(stock, macro, signal_available)
                      for stock in block["stocks"]}
            ready_count = sum(state["buy_ready"] for state in states.values())
            exit_count = sum(state["exit_watch"] for state in states.values())
            funding = {"red": "紅燈", "non_red": "非紅燈", "unknown": "待確認"}.get(
                macro.get("decision"), "待確認")
            st.caption(f"主策略符合個股與資金進場條件 {ready_count} 檔 · "
                       f"基本面轉弱需檢查 {exit_count} 檔 · 全球資金 {funding}")
            st.caption("主策略新增部位檢查近三份財報的 TTM 營益率與營收年增率。兩項任一連降兩次且達門檻時，可在「全部股票」查看原因。")
            st.caption("市場觀測使用最新正式發布的行情與已取得財報，供接下來的買賣判斷。"
                       "候選不代表帳戶已下單；持股出場仍須核對實際持倉、進場時財報與交易規則。")

            if quote:
                st.caption(f"Google 行情 {quote['day']} · {len(quote.get('quotes', {}))} 檔 · 策略資料 {macro['marketAsOf']}")
            if macro.get("researchEstimates"):
                st.caption("通膨含幾何插值研究估算（ESTIMATED_INTERPOLATED）；詳見資金數據。")
            st.caption("切換「單檔圖表」可查看個股走勢與評分；匯出包含全部篩選結果。")
            for stock in block["stocks"]:
                issue = stock.get("sourceWarning") or stock.get("sourceError")
                if issue:
                    st.warning(f"{stock['symbol']}：{issue}")
        st.caption(f"GitHub → Sheets：{'吻合' if sheet_batch == state.get('batch') and sheet_checksum == state.get('checksum') else '待同步'} · Sheets 批次 {sheet_batch or '讀取失敗'}")
        for market, info in state["markets"].items():
            label = "美股" if market == "US" else "台股"
            count = lambda value: "—" if value is None else value
            st.markdown(f"**{label}**｜研究批次 {info.get('date') or '待核對'} · 發布時間 {stamp(info.get('lastSuccessAt'))}")
            expected = info.get("expected")
            if not info.get("reason") and info.get("succeeded") == 0 and info.get("failed") == 0 and info.get("notAttempted") == expected:
                if quote and quote["market"] == market and quote["day"] > (info.get("date") or ""):
                    st.caption("新行情已接入；研究批次仍沿用上述日期。")
                else:
                    st.caption("這筆紀錄沒有處理新研究批次；不代表今天休市或沒有新行情。")
            else:
                st.caption(f"預期 {count(expected)} · 成功 {count(info.get('succeeded'))} · 失敗 {count(info.get('failed'))} · 未處理 {count(info.get('notAttempted'))}")
            if quote and quote["market"]==market:
                st.caption(f"{'Google 行情觀測' if quote.get('status') == 'REFERENCE_QUOTES_COMPLETE' else '已驗證行情'} {quote['day']} · {len(quote['quotes'])} 檔")
            if not info.get("reason"):
                continue
            errors = info.get("errors") or []
            if any(e.get("code") == "MISSING_FILING_EVIDENCE" for e in errors):
                st.caption("新財報缺少可核對的公告時點與版本資料，保留已驗證批次；不可用未證實的財報產生正式買入訊號。")
            elif info.get("marketWide"):
                st.caption("全市場資料更新未通過，保留已驗證批次。")
            else:
                st.caption("來源資料尚有異常，保留已驗證批次。")
            if info.get("affected"):
                st.caption("受影響股票：" + "、".join(info["affected"]))
            if errors:
                table([{"標的": e.get("symbol") or "市場", "資料類型": e.get("type"),
                        "錯誤": str(e.get("code")), "來源": e.get("provider"),
                        "時間": stamp(e.get("at")), "更新識別": e.get("runId"),
                        "研究批次": e.get("batch")} for e in errors], label=f"{label}資料錯誤")
            else:
                st.caption(str(info["reason"]))


def current_update_state(loaded=None):
    attempts, issue = loaded if loaded is not None else runner_attempts()
    entry = {"snapshot": data, "batch": batch, "checksum": research_state["checksum"]} if data else None
    # A newer shared Sheets publication supersedes old GitHub runner metadata.
    attempts = dict(attempts)
    if data and research_state["source"] == "sheets":
        for market, block in data["markets"].items():
            published_at = block["macro"]["lastMarketPublishedAt"]
            if published_at > attempts.get(market, {}).get("at", ""):
                attempts[market] = {
                    "market": market, "status": "published", "at": published_at,
                    "expected": len(block["stocks"]), "succeeded": len(block["stocks"]),
                    "updated": len(block["stocks"]), "failed": 0, "notAttempted": 0,
                    "us_close": data["markets"]["US"]["macro"]["marketAsOf"],
                    "tw_close": data["markets"]["TW"]["macro"]["marketAsOf"],
                    "batch": batch, "errors": [], "affected": []}
    # A successful price-only run preserves the previous strategy batch.
    for market, attempt in attempts.items():
        if attempt["status"] == "quotes_only":
            attempts[market] = attempt | {"status":"failed"}
        elif (attempt.get("unresolvedFailure") or {}).get("status") == "quotes_only":
            attempts[market] = attempt | {"unresolvedFailure":attempt["unresolvedFailure"] | {"status":"failed"}}
    return health(entry, research_state["source"], research_state["issue"] or issue, attempts=attempts)


def clear_research_caches():
    from performance.three_report_view import load as load_three_report
    load_three_report.clear()
    performance_revision.clear()
    advisor_performance.clear()
    performance_status.clear()
    primary_performance.clear()
    conditional_marks.clear()
    conditional_nav_curve.clear()
    reconstructed_tw_strategy.clear()
    market_prices.clear()
    snapshot.clear()
    runner_attempts.clear()
    sheets_pipeline_status.clear()
    research_publication.clear()


def records(data, source, batch):
    st.write(f"**來源** {source}　**批次** {batch or '封存備援'}")
    st.write(f"**同步驗收標記** {data['qa']}")
    update_status(current_update_state())
    subsystems=performance_status()
    table([{"子系統":scope,"計算狀態":row.get("calculationStatus",row.get("status")),
            "資料品質":("公告時間及官方累計數值比對：驗證通過"
                        if scope=="TW" and row.get("numericEvidenceProgress")
                        else row.get("evidenceStatus",row.get("status"))),
            "績效日期":row.get("through"),"要求日期":row.get("requested"),
            "錯誤":row.get("detail") or row.get("valuationError") or row.get("evidenceError") or ""}
           for scope,row in subsystems.items()],label="績效子系統獨立驗收")
    attempts, _ = runner_attempts()
    for attempt in attempts.values():
        result = {"same_close":"同一收盤，保留快照","failed":"來源更新失敗","published":"研究批次已發布","quotes_only":"行情已發布，策略批次待驗證"}[attempt["status"]]
        st.write(f"**最近雲端收盤工作** {attempt['market']} · {result} · {stamp(attempt.get('at'))}")
        if attempt["status"] == "failed":
            st.warning("最近一次更新未通過。頁面沿用已核對快照。")
    for label,market in MARKETS.items():
        block=data["markets"][market]
        macro=block["macro"]
        st.write(f"**{label}**　收盤 {macro['marketAsOf']} · 發布 {stamp(macro.get('lastMarketPublishedAt'))} · {macro['ruleVersion']}")
    table([{"市場":j["market"],"狀態":j["status"],"處理數":j.get("updated"),"失敗數":j.get("failed"),
        "沿用數":j.get("retained"),"備援數":j.get("fallback"),"更新時間":stamp(j.get("updated_at"))} for j in data["jobs"]], label="收盤工作紀錄")
    st.markdown("""### 策略規則
- **主策略 A** 最多十檔核心。**B** 在核心補滿後，從已通過原始進場條件的候選中加買，分數須嚴格超過當日核心最高分。每筆以當時淨值 10% 為目標，額外部位與核心共用出場規則。
- **基本面門檻** TTM 營收年增至少 10%、最新單季營收不年減、營益率和營業現金流率為正。依原版納入財報時效與相較前次財報惡化條件。
- **候選排名** 美股依四項基本面 75% 與同產業 P/S 25% 評分。台股依營收年增 50%、營益率 25%、營業現金流率 25% 評分。單檔明細顯示百分位、權重與貢獻分。
- **背離長抱** 保留原版技術背離與資金條件。研究排名、正式訊號與封存後靜態估值分開呈現。
""")
    report_file("下載研究驗收紀錄","phase1-acceptance.md")


def market_page():
    market = market_picker(market_controls, label_visibility="collapsed")
    # Current funding temperature is a live market-observation signal, not
    # historical backtest context. Keep it prominent ONLY on this page.
    if data is not None:
        funding_dashboard(data["markets"][market]["macro"])
    # Load the two independent public files concurrently.
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts=pool.submit(runner_attempts)
        prices=pool.submit(market_prices,market)
        state=current_update_state(attempts.result())
        quote=prices.result()
    block = (data or {}).get("markets", {}).get(market)
    update_status(state, quote, block, state["markets"][market]["usable"])
    if block is None:
        return
    markets(market, block, state["markets"][market]["usable"], quote)


def advisor_page():
    with st.container(horizontal=True, gap="small"):
        advisor_page = st.segmented_control("顧問風控研究", ["ETF／基金／債券", "台灣可申購共同基金"],
                                            default="ETF／基金／債券", label_visibility="collapsed",
                                            key="bank-advisor-page")
        if advisor_page == "台灣可申購共同基金":
            fund_view = st.segmented_control("基金研究功能", ["基金查詢", "同期間排名"], default="基金查詢",
                                             label_visibility="collapsed", key="tw-fund-mode")
    if advisor_page=="台灣可申購共同基金":
        render_taiwan_fund_research(fund_view)
    else:
        advisor(research, data["markets"]["US"]["macro"]["marketAsOf"] if data else None)


layout_style()
sidebar_brand()
data, research_state = snapshot()
batch = research_state["batch"]
source = {"github":"GitHub 正式研究", "sheets":"Google Sheets", "last_verified":"上次成功快取"}.get(research_state["source"], "研究資料待核對")
research, baseline, nav = load_archive()
page = st.navigation([
    st.Page(market_page, title="市場觀測", icon=":material/monitoring:", default=True),
    st.Page(lambda: backtest(research, nav), title="主策略回測", icon=":material/timeline:", url_path="backtest"),
    st.Page(lambda: tracking(data, baseline) if data else st.warning("研究快照待核對，靜態估值暫停。"), title="策略模擬", icon=":material/stacked_line_chart:", url_path="simulation"),
    st.Page(advisor_page, title="顧問風控", icon=":material/shield:", url_path="advisor"),
    st.Page(lambda: records(data, source, batch) if data else st.warning(research_state["issue"] or "研究快照待核對。"), title="更新紀錄與規則", icon=":material/history:", url_path="updates"),
], expanded=True)

with st.container(key="bank-content"):
    header(page.title)
    if page.title == "市場觀測":
        status, market_controls, refresh = st.columns([5, 1, 1.2], vertical_alignment="center")
    else:
        status, refresh = st.columns([5, 1], vertical_alignment="center")
    with status:
        if data:
            st.caption(f"美股更新至 {data['markets']['US']['macro']['marketAsOf']}"
                       f"　·　台股更新至 {data['markets']['TW']['macro']['marketAsOf']}")
        else:
            st.caption("公開研究日期待核對，歷史回測仍可查看。")
    if data:
        for market,label in (("US","美股"),("TW","台股")):
            coverage=data["markets"][market]["macro"].get("quoteCoverage",{})
            if coverage.get("status")=="PARTIAL":
                pool=data["markets"][market]["macro"].get("researchPool",{})
                if market=="US" and pool.get("selectionPolicy")=="qqq-current-v1":
                    selected=set(pool["latestQQQSymbols"])
                    affected=[symbol for symbol in coverage["affected"] if symbol in selected]
                    outside=[symbol for symbol in coverage["affected"] if symbol not in selected]
                    if affected:st.warning("QQQ 成分股行情待核對："+"、".join(affected)+"；暫停這些股票的新買入訊號。")
                    if outside:st.caption("池外舊股行情待核對："+"、".join(outside)+"。QQQ 資料完成數見下方完整清單。")
                else:
                    st.warning(f"{label}部分更新：{coverage['updated']} 檔成功，{coverage['retained']} 檔保留前次資料（{'、'.join(coverage['affected'])}）；異常個股暫停新買入訊號。")
    refresh.button("重新讀取資料", on_click=clear_research_caches)
    page.run()
