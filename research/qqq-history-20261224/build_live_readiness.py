"""Join current official roster, formal publication and research-cache coverage.

This is a read-only report. Cached file presence is never entry qualification.
"""
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import argparse
import csv
import hashlib
import json
import sys

ROOT=Path(__file__).resolve().parent
parser=argparse.ArgumentParser()
parser.add_argument('release',type=Path)
args=parser.parse_args()
sys.path.insert(0,str(ROOT.parents[1]))
from shared.pool_membership import collectible_members
from shared.candidates import candidate_status
from shared.validation import validate

release=json.loads(args.release.read_text())
snapshot=validate(release['snapshot']);block=snapshot['markets']['US'];macro=block['macro'];pool=macro['researchPool']
observed={s['symbol']:s for s in block['stocks']}
members={m['symbol']:m for m in pool['members']}
holdings=json.loads((ROOT.parents[1]/'docs/qqq-holdings-20261222.json').read_text())
official={h['ticker']:h for h in holdings['holdings'] if h['securityTypeCode'] in ('COM','ADR','DRNY')}
assert set(official)==set(pool['latestQQQSymbols'])
with (ROOT/'results/symbol-input-coverage.csv').open() as f:coverage={r['symbol']:r for r in csv.DictReader(f)}
with (ROOT/'results/new-financial-field-gaps.csv').open() as f:gaps={r['symbol']:r for r in csv.DictReader(f)}
latest_path=ROOT/'results/QQQ_101_Latest_Data_Audit_20261224.csv'
latest={}
if latest_path.exists():
    with latest_path.open(encoding='utf-8-sig') as f:latest={r['代號']:r for r in csv.DictReader(f)}
    assert set(latest)==set(official) and all(r['檢查收盤']==macro['marketAsOf'] for r in latest.values())
financial_status={'ok':'已取得可比財報','insufficient_quarterly_revenue':'可比季度不足',
                  'incomplete_financial_fields':'財報欄位不足','missing_sec_identity':'公司身分待核對'}
windows={s['symbol']:s for s in json.loads((ROOT/'current-security-acquisition.json').read_text())['securities']}
ambiguous=set(windows)
collectible={m['symbol'] for m in collectible_members(pool,macro['marketAsOf'])}
rows=[]
for symbol,h in sorted(official.items()):
    stock=observed.get(symbol);member=members.get(symbol,{})
    cache=coverage[symbol];state=candidate_status(stock,macro,True) if stock else None
    missing=gaps.get(symbol,{}).get('missing_across_all_events','')
    next_actions=[]
    if not stock and macro['marketAsOf']<member.get('eligibleAfter','9999-12-31'):
        next_actions.append('等待首個符合可用日期的正式收盤；不倒填本收盤')
    if symbol in ambiguous:next_actions.append('已核對現行證券限定區間；更早代號／股別歷史與估值股數仍待驗證')
    if missing:next_actions.append('研究快取缺欄位：'+missing)
    if not stock and not missing and symbol not in ambiguous:next_actions.append('核對快取完整性與資料可用日後接入')
    if stock:next_actions.append('已正式接入；依既有條件持續檢查')
    rows.append({'代號':symbol,'公司':h['issuerName'],'QQQ名單日期':holdings['effectiveBusinessDate'],
        '正式接入':'是' if stock else '否','正式策略收盤':macro['marketAsOf'],
        '正式個股行情日':stock['priceDate'] if stock else '',
        '正式研究排名':stock['researchRank']['rank'] if stock and stock.get('researchRank') else '',
        '正式新增條件':state['entry_label'] if stock else '尚未正式接入・不產生買入訊號',
        '最早可參與收盤':member.get('eligibleAfter','既有追蹤標的'),
        '本收盤允許新股收集':'是' if symbol in collectible else '否',
        '先前接入檢查財報狀態':financial_status.get(member.get('financialStatus'),'既有正式資料' if stock else '尚待核對'),
        '研究快取有行情檔':'是' if cache['price_file_exists']=='True' else '否',
        '本輪限定行情起日':windows.get(symbol,{}).get('acquire_from',''),
        '研究快取曾有完整財報事件':'是' if cache['has_complete_financial_events']=='True' else '否',
        '研究快取狀態說明':'檔案存在／欄位覆蓋，不代表正式資格或全歷史覆蓋',
        '先前待補原因':'；'.join(member.get('reasons',[])),
        '下一處理':'；'.join(next_actions)})
    if symbol in latest:
        audited=latest[symbol]
        rows[-1].update({'最新盤點指定收盤':audited['檢查收盤'],
                        '研究行情快取最新日':audited['研究行情快取最新日'],
                        '正式快照同日行情可重用':audited['正式快照同日行情可重用'],
                        '指定收盤行情已有保存來源':audited['指定收盤行情已有保存來源'],
                        '指定收盤離線財報分類':audited['離線資料分類'],
                        '指定收盤離線必需欄位齊全':audited['離線必需欄位齊全'],
                        '指定收盤離線財報與股數期限':audited['財報與股數均180天內'],
                        '指定收盤欠缺欄位':audited['本輪欠缺欄位']})
assert len(rows)==101 and len({r['代號'] for r in rows})==101
summary={'as_of':datetime.now(ZoneInfo('Asia/Taipei')).isoformat(),
    'input_sha256':hashlib.sha256(args.release.read_bytes()).hexdigest(),
    'official_close':macro['marketAsOf'],'membership_as_of':holdings['effectiveBusinessDate'],
    'qqq_equity_lines':len(rows),'formally_observed':sum(r['正式接入']=='是' for r in rows),
    'pending_formal_onboarding':sum(r['正式接入']=='否' for r in rows),
    'collectible_at_formal_close':len(collectible),'cache_price_file_present':sum(r['研究快取有行情檔']=='是' for r in rows),
    'cache_ever_had_complete_financial_event':sum(r['研究快取曾有完整財報事件']=='是' for r in rows),
    'ranked':sum(bool(r['正式研究排名']) for r in rows),
    'new_entry_condition_passed':sum(r['正式新增條件']=='符合進場條件' for r in rows),
    'external_market_data_requests':0,'research_cache_is_not_strategy_approval':True}
if latest:
    summary['latest_saved_input_audit']={
        'as_of_close':macro['marketAsOf'],
        'fields_complete':sum(r['離線必需欄位齊全']=='是' for r in latest.values()),
        'fields_and_age_ok':sum(r['離線資料分類']=='欄位與期限通過・仍待正式驗證' for r in latest.values()),
        'research_price_cache_current':sum(r['研究行情到指定收盤']=='是' for r in latest.values()),
        'same_close_quote_available_from_saved_sources':sum(r['指定收盤行情已有保存來源']=='是' for r in latest.values()),
        'not_entry_approval':True}
out=ROOT/'results';target=out/'QQQ_101_Readiness_20261224.csv'
with target.open('w',encoding='utf-8-sig',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
(out/'QQQ_101_Readiness_20261224.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(summary,ensure_ascii=False,indent=2))
