"""Display the saved announcement-clock A/B backtest."""
import gzip
import json
from functools import lru_cache
from pathlib import Path
from urllib.request import Request, urlopen

import streamlit as st

import pandas as pd


@lru_cache(maxsize=1)
def load_archive():
    path = Path(__file__).resolve().parents[1] / "data/three-report-main-ab.json.gz"
    data = json.loads(gzip.decompress(path.read_bytes()))
    assert data["schema"] == 1 and data["strategy"] == "three-report-main-ab"
    assert set(data["cohorts"]) == {str(y) for y in range(2006, 2027)}
    assert len(data["summary"]) == 42
    for year, cohort in data["cohorts"].items():
        points = cohort["nav"]
        assert points[-1][0] == data["through"]
        assert [p[0] for p in points] == sorted({p[0] for p in points})
        assert all(len(p) == 3 and all(v > 0 for v in p[1:]) for p in points)
        for i, plan in enumerate("AB", 1):
            summary = next(r for r in data["summary"] if r["year"] == year and r["variant"] == plan)
            assert abs(points[-1][i] - 1 - float(summary["total_return"])) < 1e-8
    return data


@st.cache_data(ttl=90, show_spinner=False)
def load(revision='performance-data'):
    archived = load_archive()
    url = ("https://raw.githubusercontent.com/monstervincentw-glitch/"
           f"growth-observatory-bank/{revision}/three-report/US/release.json.gz")
    try:
        with urlopen(Request(url, headers={"Cache-Control": "no-cache"}), timeout=15) as response:
            payload = response.read(8_000_001)
        if len(payload) > 8_000_000:
            raise ValueError("回測更新超過大小限制")
        current = json.loads(gzip.decompress(payload))
        if (current.get("strategy") != archived["strategy"] or
                current.get("through", "") < archived["through"] or
                set(current["cohorts"]) != set(archived["cohorts"]) or
                len(current["summary"]) != 42):
            raise ValueError("回測更新批次不完整")
        for year, cohort in archived["cohorts"].items():
            points = current["cohorts"][year]["nav"]
            if points[:len(cohort["nav"])] != cohort["nav"]:
                raise ValueError("每日續算與原始回測有衝突")
            if (points[-1][0] != current["through"] or
                    [p[0] for p in points] != sorted({p[0] for p in points}) or
                    not all(len(p) == 3 and all(isinstance(v, (float, int)) and v > 0 for v in p[1:]) for p in points)):
                raise ValueError("每日續算日期或數值異常")
        return current
    except (OSError, ValueError, KeyError, TypeError) as error:
        return {**archived, "updateIssue": type(error).__name__}


def window(data, year, end_year):
    frame = pd.DataFrame(data["cohorts"][str(year)]["nav"], columns=["日期", "A", "B"])
    frame["日期"] = pd.to_datetime(frame["日期"])
    frame = frame.loc[frame["日期"].dt.year.le(end_year)].copy()
    base = pd.DataFrame({"日期": [pd.Timestamp(year=year, month=1, day=1)], "A": [1.], "B": [1.]})
    return pd.concat([base, frame], ignore_index=True)


def statistics(frame, plan):
    nav = frame[plan]
    sessions = len(frame) - 1
    return {
        "累計報酬": nav.iloc[-1] - 1,
        "年化報酬": nav.iloc[-1] ** (252 / sessions) - 1 if sessions >= 252 else None,
        "最大回撤": (nav / nav.cummax() - 1).min(),
    }


def render(st, chart, table, legacy, *, revision='performance-data'):
    st.warning("舊研究使用固定科技股池；尚未完成歷史 QQQ 成分股驗證。以下績效不能視為 QQQ 成分股策略的有效性證據。")
    data = load(revision)
    controls = st.columns(2)
    year = controls[0].selectbox("歷史淨值起始年", list(range(2026, 2005, -1)), key="three-start-US")
    end_year = controls[1].selectbox("歷史淨值結束年", list(range(2026, year - 1, -1)), key=f"three-end-US-{year}")
    st.caption(f"三份財報門檻 · 財報公布後首個正常開盤成交 · 回測截至 {data['through']}")
    if data.get('macroBasis', {}).get('dataBasis') == 'RESEARCH_ESTIMATED':
        st.caption('2025/10 CPI 採既定幾何插值估算。')
    if data.get("updateIssue"):
        st.warning("每日續算資料暫時無法讀取，顯示最後可核對的封存結果。")
    section = st.segmented_control(
        "回測內容區塊", ["淨值總覽", "歷年績效", "歷史研究"],
        default="淨值總覽", key="three-section-US", label_visibility="collapsed",
    )
    pct = lambda value: "—" if value is None else f"{value:+,.2%}"
    if section == "歷史研究":
        legacy("US")
        return
    frame = window(data, year, end_year)
    if section == "歷年績效":
        rows = []
        for inception in range(2006, end_year + 1):
            cohort = window(data, inception, end_year)
            row = {"起始年": inception, "資料截至": str(cohort["日期"].iloc[-1].date())}
            for plan in "AB":
                row.update({f"{plan} {k}": pct(v) for k, v in statistics(cohort, plan).items()})
            rows.append(row)
        table(rows, label="三份財報 A／B 各年起跑比較")
        st.download_button("下載各年比較 CSV", pd.DataFrame(rows).to_csv(index=False).encode("utf-8-sig"),
                           "three-report-ab-comparison.csv", "text/csv")
    else:
        st.subheader(f"A／B 歷史淨值 · {year}～{end_year}")
        chart(frame, "日期", ["A", "B"], ylabel="淨值倍數", height=305)
        values = {p: statistics(frame, p) for p in "AB"}
        cols = st.columns(4)
        for i, p in enumerate("AB"):
            cols[i].metric(f"{p} 區間累積報酬", pct(values[p]["累計報酬"]))
            cols[i + 2].metric(f"{p} 最大回撤", pct(values[p]["最大回撤"]))
        table([{"方案": p, **{k: pct(v) for k, v in values[p].items()}} for p in "AB"], label="A／B 區間績效")
        st.caption(f"實際淨值截至 {frame['日期'].iloc[-1].date()} · 每日淨值 · 初始本金 1")
        with st.expander("交易與期末持股"):
            st.caption(f"期末持股截至 {data['through']}。")
            for plan in "AB":
                cohort = data["cohorts"][str(year)]
                st.write(f"{plan} 版期末持股")
                table(cohort["positions"][plan], label=f"{plan} 版期末持股")
                orders = pd.DataFrame(cohort["orders"][plan])
                orders = orders.loc[pd.to_datetime(orders["date"]).dt.year.le(end_year)]
                st.download_button(f"下載 {plan} 版所選區間交易", orders.to_csv(index=False).encode("utf-8-sig"),
                                   f"three-report-{year}-{end_year}-{plan}-orders.csv", "text/csv")
        st.download_button("下載所選區間每日淨值", frame.to_csv(index=False).encode("utf-8-sig"),
                           f"three-report-{year}-{end_year}-nav.csv", "text/csv")
    with st.expander("買入與成交規則"):
        st.write("近三份連續財報中，TTM 營益率連降兩次且累計至少 5 個百分點，或 TTM 營收年增率連降兩次且累計至少 10 個百分點，即暫停新買與買回。資料不足時暫停新增。")
        st.write("A 最多十檔。B 先補核心十檔，剩餘現金嚴格超過開盤淨值 10%，且候選分數高於當下所有持股最高分時，允許新增一筆 10% 淨值的額外部位，金額含成本。")
        st.write("資金溫度按利率、金融條件、通膨三類計分，兩分清倉。單邊成本 0.15%。盤前已公布可用當日開盤，盤中及盤後公布用下一交易日開盤。")
        st.caption("固定 89 檔美股研究池，存在存續選樣限制。早期金融條件採信用利差代理，較早公告時間缺證據時採可核對的原始申報時間。")
