"""Reuse whole newer published objects for current input review, never history.

Same-CIK/company/market/currency and filing-clock checks do not verify class
shares or reconstruct the original announcement time. No individual field merge.
"""
from pathlib import Path
from datetime import date,timedelta
import argparse,copy,csv,hashlib,json,sys
from audit_current_financials import classify,clean

ROOT=Path(__file__).resolve().parent

def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False).encode()).hexdigest()

def select_whole_object(symbol,expected_cik,stock,raw,asof):
    decision={'symbol':symbol,'reuse':False,'reason':'NO_MATCHED_FORMAL_OBJECT',
              'raw_period':raw.get('latest_period'),'formal_period':None,
              'historical_event_approved':False,'entry_approved':False}
    if not stock:return decision
    f=stock.get('financial',{});decision['formal_period']=f.get('latest_period')
    try:matched=int(stock.get('cik',-1))==expected_cik
    except (ValueError,TypeError):matched=False
    if (not matched or stock.get('market')!='US' or stock.get('symbol')!=symbol
        or stock.get('currency')!='USD' or stock.get('key')!='US:'+symbol):
        decision['reason']='IDENTITY_MARKET_OR_CURRENCY_MISMATCH';return decision
    cutoff=(date.fromisoformat(asof)-timedelta(days=2)).isoformat()
    if (not f.get('latest_period') or f['latest_period']>asof or not f.get('max_input_filed')
        or f['max_input_filed']>cutoff or not f.get('financial_event_date')
        or f['financial_event_date']>asof):
        decision['reason']='PERIOD_OR_FILING_NOT_AVAILABLE_AT_PINNED_CLOCK';return decision
    if f['latest_period']<=(raw.get('latest_period') or ''):
        decision['reason']='NO_NEWER_FINANCIAL_PERIOD';return decision
    decision.update(reuse=True,reason='NEWER_PUBLISHED_WHOLE_FINANCIAL_OBJECT',
                    financial=copy.deepcopy(f),financial_sha256=digest(f),
                    observed_at=stock.get('financialObservedAt'),
                    classification=classify(f,asof,['USD']),
                    scope='CURRENT_RESEARCH_ONLY_NOT_HISTORICAL_PIT_APPROVAL')
    return decision

def main():
    parser=argparse.ArgumentParser();parser.add_argument('release',type=Path);args=parser.parse_args()
    def offline(event,args):
        if event=='socket.connect':raise RuntimeError('Published financial review forbids network access')
    sys.addaudithook(offline)
    raw_release=args.release.read_bytes();release=json.loads(raw_release)
    block=release['snapshot']['markets']['US'];asof=block['macro']['marketAsOf']
    stocks={s['symbol']:s for s in block['stocks']}
    audit_path=ROOT/'results/QQQ_101_Latest_Data_Audit_20261224.json'
    audit=json.loads(audit_path.read_bytes())
    if audit['summary']['as_of_close']!=asof:raise ValueError('Close date mismatch')
    with (ROOT/'results/QQQ_101_Latest_Data_Audit_20261224.csv').open(encoding='utf-8-sig') as f:
        rows={r['代號']:r for r in csv.DictReader(f)}
    quote_path=ROOT/'results/saved-close-quotes-phase-05.json'
    saved_quotes=json.loads(quote_path.read_bytes())
    if saved_quotes['as_of_close']!=asof:raise ValueError('Saved quote close mismatch')
    decisions={};view=[]
    for symbol,record in sorted(audit['securities'].items()):
        source=record.get('audit') or {};raw=source.get('snapshot',{})
        expected_cik=source.get('source',{}).get('cik',-1)
        decision=select_whole_object(symbol,expected_cik,stocks.get(symbol),raw,asof)
        decisions[symbol]=decision
        f=decision['financial'] if decision['reuse'] else raw
        state=decision.get('classification') or source
        base=rows[symbol]
        quote=saved_quotes['quotes'].get(symbol,{})
        view.append({'代號':symbol,'公司':base['公司'],'指定收盤':asof,'正式已接入':base['正式已接入'],
                     '當期保存收盤價':quote.get('close'),'行情幣別':quote.get('currency',''),
                     '當期保存行情來源':('已保存正式行情' if quote.get('source_kind')=='SAVED_FORMAL_SNAPSHOT' else
                                        'Yahoo研究行情・待正式驗證' if quote else '尚缺資料'),
                     '當期財報來源':'已保存正式財報・整份重用' if decision['reuse'] else '研究原始財報快取',
                     '原研究財報期末':raw.get('latest_period',''),'當期選用財報期末':f.get('latest_period',''),
                     '當期選用最大申報日':f.get('max_input_filed',''),
                     '當期選用股數日期':f.get('shares_date',''),
                     '當期必需欄位齊全':'是' if state.get('fields_complete') else '否',
                     '當期欄位與期限通過':'是' if state.get('fields_and_age_ok') else '否',
                     '當期仍缺欄位':';'.join(state.get('missing',[])),
                     '指定收盤行情已有保存來源':base['指定收盤行情已有保存來源'],
                     '重用物件SHA256':decision.get('financial_sha256',''),
                     '正式進場資格由本輪核准':'否','歷史事件由本輪更新':'否'})
    reused=[d for d in decisions.values() if d['reuse']]
    summary={'phase':'05_PUBLISHED_FINANCIAL_REUSE_REVIEW','as_of_close':asof,'rows':len(view),
             'formal_objects_reviewed':sum(s in stocks for s in decisions),'newer_whole_objects_reused':len(reused),
             'selected_current_fields_complete':sum(r['當期必需欄位齊全']=='是' for r in view),
             'selected_current_fields_and_age_ok':sum(r['當期欄位與期限通過']=='是' for r in view),
             'all_selected_filing_dates_before_pinned_clock':all(d['financial']['max_input_filed']<=
                (date.fromisoformat(asof)-timedelta(days=2)).isoformat() for d in reused),
             'financial_provider_requests':0,'partial_field_merges':0,
             'source_release_sha256':hashlib.sha256(raw_release).hexdigest(),
             'source_audit_sha256':hashlib.sha256(audit_path.read_bytes()).hexdigest(),
             'formal_admission_changed':False,'historical_events_changed':False,
             'limitations':['Published objects preserve existing missing values; no share inference',
                           'Filing+2-day review is not original announcement-time verification',
                           'Newer financial period does not mean fundamental or entry conditions passed']}
    assert len(view)==101 and summary['all_selected_filing_dates_before_pinned_clock']
    out=ROOT/'results'
    with (out/'QQQ_101_Current_Data_View_20261224.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(view[0]));writer.writeheader();writer.writerows(view)
    (out/'published-financial-reuse-phase-05.json').write_text(json.dumps(clean({'summary':summary,'securities':decisions}),ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    queue_path=out/'phase-05-followup-queue.csv'
    if queue_path.exists():
        with queue_path.open(encoding='utf-8-sig') as f:queued=list(csv.DictReader(f))
        for row in queued:
            decision=decisions.get(row['symbol'],{})
            if row['category']=='研究原始財報缺口' and decision.get('reuse'):
                row['target_period']=decision['financial']['latest_period']
                row['source_to_check']='依整份重用的當期財報，核對同季官方原文及股別股數；不拼接舊股數'
                row['reason']='當期整份財報仍待補：'+';'.join(decision['classification']['missing'])
        with queue_path.open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=['symbol','category','target_period','source_to_check','reason',
                                               'requests_executed','formal_admission_approved'])
            writer.writeheader();writer.writerows(queued)
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
