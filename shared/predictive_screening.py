"""Immediate forward-looking QQQ decisions using the latest available evidence."""
from datetime import date,datetime
from zoneinfo import ZoneInfo


def preview_rows(block, signal_available=True):
    from shared.pool_membership import pool_rows
    rows=pool_rows(block,signal_available)
    macro=block['macro'];decision=macro.get('decision','unknown')
    for row in rows:
        formal=row['選股結果'];notes=[];negative=[]
        values=[row.get(k) for k in ('營收TTM年增(%)','最新季營收年增(%)','營益率(%)','營業現金流率(%)')]
        growth,quarter,margin,cash=values
        if isinstance(growth,(int,float)) and growth<10:negative.append('TTM營收成長低於10%')
        if isinstance(quarter,(int,float)) and quarter<0:negative.append('最新季營收年減')
        if isinstance(margin,(int,float)) and margin<=0:negative.append('營業利益率不為正')
        if isinstance(cash,(int,float)) and cash<=0:negative.append('營業現金流率不為正')
        missing=[name for name,value in zip(('TTM營收成長','單季營收成長','營益率','營業現金流率'),values) if not isinstance(value,(int,float))]
        if row.get('行情日')!=macro['marketAsOf']:notes.append('行情沿用 '+str(row.get('行情日') or '未知日期'))
        if row.get('財報資料來源')!='正式發布資料':notes.append('採已保存財報 '+str(row.get('財報期末') or '期別待補'))
        if row.get('三份財報') in ('待取得','insufficient'):notes.append('三份財報趨勢待補')
        if row.get('可用交易日') is not None and row['可用交易日']<252:notes.append('交易歷史未滿252日')
        if row.get('20日平均成交額(USD)') is None:notes.append('流動性資料待更新')
        if row.get('P/S') is None:notes.append('估值資料待更新')
        if missing:notes.append('尚缺 '+ '、'.join(missing))
        if decision=='red':
            action='賣出預判／暫停新增';basis='全球資金溫度已達紅燈出場門檻';kind='exit'
        elif formal=='符合進場條件':
            action='推薦買入';basis='現行基本面、資金、交易及三份財報條件通過';kind='buy'
        elif negative or formal=='基本面未達門檻':
            action='賣出預判／不買入';basis='；'.join(negative) or row['原因'];kind='exit'
        elif '趨勢轉弱' in formal:
            action='不新增・趨勢轉弱';basis='近三份財報趨勢轉弱';kind='watch'
        elif formal=='交易條件不符':
            action='暫不買入・交易門檻';basis=row['原因'];kind='watch'
        elif not missing and decision=='non_red':
            action='預判買入・資料待更新';basis='已知基本面通過且資金非紅燈；其餘待更新條件見旁欄';kind='buy_preview'
        elif not missing:
            action='偏多觀察・資金待確認';basis='已知基本面通過，資金尚待確認';kind='watch'
        elif len(missing)<3 and not negative:
            action='觀察・依已知資料續判';basis='已知欄位未見轉弱；尚不足以確認全部買入條件';kind='watch'
        else:
            action='尚無足夠資料預判';basis='缺乏可比財報，不推定公司轉弱';kind='unknown'
        row.update({'策略預判':action,'預判依據':basis,'待更新項目':'；'.join(notes) or '目前無缺漏',
                    '預判資料截止':row.get('財報核對截止'),'收盤核對結果':formal,'_kind':kind})
    return rows


def render(st, block, signal_available=True, supplier=None, refresh=None):
    @st.fragment(run_every='60s')
    def panel():
        st.subheader('QQQ 即時選股預判')
        clicked=st.button('立即篩選 QQQ',key='qqq-screen-now')
        if clicked and refresh:refresh()
        try:
            current=(supplier() if supplier else block) or st.session_state.get('qqq-preview-last-good') or block
            st.session_state['qqq-preview-last-good']=current
        except Exception:
            current=st.session_state.get('qqq-preview-last-good') or block
            st.caption('更新來源暫時無法讀取，先依最後可得資料續作預判。')
        rows=preview_rows(current,signal_available)
        if not rows:
            st.info('QQQ 名單尚未讀取，先保留現有持股監控。')
            return
        pool=current['macro'].get('researchPool') or {}
        counts={kind:sum(r['_kind']==kind for r in rows) for kind in ('buy','buy_preview','exit','watch','unknown')}
        st.caption(f"QQQ {len(rows)} 檔｜推薦買入 {counts['buy']}｜買入預判 {counts['buy_preview']}｜轉弱／賣出檢查 {counts['exit']}｜判斷時間 {datetime.now(ZoneInfo('Asia/Taipei')).strftime('%m/%d %H:%M:%S')}")
        st.caption('每60秒重新判斷。採最新可得價格、財報與資金資料；資料日期及待更新項目逐檔列示。賣出檢查套用於持股，未持有者視為不買入。')
        view=st.radio('預判清單',['買入與買入預判','轉弱／賣出檢查','全部 QQQ'],horizontal=True,key='qqq-predictive-view')
        shown=[r for r in rows if view=='全部 QQQ' or (view=='買入與買入預判' and r['_kind'] in ('buy','buy_preview')) or (view=='轉弱／賣出檢查' and r['_kind']=='exit')]
        lead=['代號','公司','策略預判','排名','總分','收盤','行情日','財報期末','預判依據','待更新項目','收盤核對結果']
        def public(row):return {k:row.get(k) for k in lead+[k for k in row if k not in lead and not k.startswith('_')]}
        shown.sort(key=lambda r:(r['_kind']!='buy',r.get('排名') or 10000,r['代號']))
        st.dataframe([public(r) for r in shown],hide_index=True,use_container_width=True)
        import csv,io
        output=io.StringIO();writer=csv.DictWriter(output,fieldnames=list(public(rows[0])));writer.writeheader();writer.writerows(public(r) for r in rows)
        st.download_button('下載完整 QQQ 預判資料 CSV',output.getvalue().encode('utf-8-sig'),'QQQ_predictive_'+current['macro']['marketAsOf']+'.csv','text/csv')
    panel()
