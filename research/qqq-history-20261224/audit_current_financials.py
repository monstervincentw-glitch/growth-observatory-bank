"""Audit current 101 securities as of a pinned close, using only saved inputs.

Cached fields and formal admission remain separate. This emits no entry signals,
new historical events, rankings, or performance. Same-CIK facts reuse is issuer
research only, never evidence of aggregate class shares or historical prices.
"""
from pathlib import Path
from datetime import date,timedelta,datetime,timezone
from zoneinfo import ZoneInfo
from concurrent.futures import ProcessPoolExecutor
import argparse,csv,hashlib,importlib.util,json,math,sys
from ifrs_adapter import snapshot as ifrs_snapshot,extract_rows,quarters as ifrs_quarters

ROOT=Path(__file__).resolve().parent
NUMERIC=['revenue_growth','quarterly_growth','growth_acceleration','operating_margin',
         'cfo_margin','revenue_ttm','shares','financial_age_days']
DATED=['latest_period','max_input_filed','shares_date']
REVENUE_TAGS={'Revenue','RevenueFromContractWithCustomerExcludingAssessedTax','Revenues',
              'SalesRevenueNet','SalesRevenueGoodsNet','RevenueFromContractWithCustomerIncludingAssessedTax'}
FORMS={'10-K','10-K/A','10-Q','10-Q/A','20-F','20-F/A','40-F','40-F/A','6-K','6-K/A'}

def offline(event,args):
    if event=='socket.connect':raise RuntimeError('Current financial audit forbids network access')

def finite(v):
    return isinstance(v,(float,int)) and not isinstance(v,bool) and math.isfinite(v)

def clean(value):
    if isinstance(value,dict):return {k:clean(v) for k,v in value.items()}
    if isinstance(value,list):return [clean(v) for v in value]
    if isinstance(value,float) and not math.isfinite(value):return None
    return value

def metadata(payload,asof):
    cutoff=(date.fromisoformat(asof)-timedelta(days=2)).isoformat()
    periods=[];filed=[];currencies=set();count=0
    for taxonomy,tags in payload.get('facts',{}).items():
        if taxonomy not in ('us-gaap','ifrs-full'):continue
        for tag,body in tags.items():
            if tag not in REVENUE_TAGS:continue
            for unit,rows in body.get('units',{}).items():
                for row in rows:
                    if (row.get('form') in FORMS and row.get('start') and
                        row.get('filed','9999')<=cutoff and row.get('end','9999')<=asof):
                        periods.append(row['end']);filed.append(row['filed']);currencies.add(unit);count+=1
    return {'latest_known_revenue_period':max(periods,default=''),
            'latest_known_revenue_filed':max(filed,default=''),
            'revenue_currencies':sorted(currencies),'known_revenue_source_rows':count}

def source_rank(record):
    m=record['metadata']
    return (m['latest_known_revenue_period'],m['latest_known_revenue_filed'],
            m['known_revenue_source_rows'],record['sha256'])

def choose_sources(symbols,mapping,by_cik):
    result={}
    for symbol in symbols:
        candidates=by_cik.get(mapping.get(symbol),[])
        if candidates:result[symbol]=max(candidates,key=source_rank)
    return result

def classify(financial,asof,currencies):
    missing=[key for key in NUMERIC if not finite(financial.get(key))]
    missing += [key for key in DATED if not financial.get(key)]
    if financial.get('financial_status')!='ok':
        status='幣別／可比季度待補' if currencies and 'USD' not in currencies else '可比季度／來源待補'
        return {'status':status,'missing':missing,'fields_complete':False,
                'financial_fresh':False,'shares_fresh':False,'fields_and_age_ok':False}
    complete=not missing
    financial_fresh=finite(financial.get('financial_age_days')) and 0<=financial['financial_age_days']<=180
    shares_fresh=False
    if financial.get('shares_date'):
        shares_fresh=0<=(date.fromisoformat(asof)-date.fromisoformat(financial['shares_date'])).days<=180
    if complete:
        cutoff=(date.fromisoformat(asof)-timedelta(days=2)).isoformat()
        if financial['max_input_filed']>cutoff or financial['latest_period']>asof:
            raise ValueError('Snapshot contains unavailable or future source data')
    status=('欄位與期限通過・仍待正式驗證' if complete and financial_fresh and shares_fresh else
            '欄位缺漏' if not complete else '財報／股數資料逾期')
    return {'status':status,'missing':missing,'fields_complete':complete,
            'financial_fresh':financial_fresh,'shares_fresh':shares_fresh,
            'fields_and_age_ok':complete and financial_fresh and shares_fresh}

def formal_quote_available(stock,asof):
    return bool(stock and stock.get('integrity') is True and not stock.get('sourceError')
                and not stock.get('marketEvent') and stock.get('priceDate')==asof
                and finite(stock.get('close')) and stock['close']>0
                and stock.get('priceValidation',{}).get('cutoff')==asof)

def initialize(source):
    global archive
    spec=importlib.util.spec_from_file_location('archived_financial_for_audit',source)
    archive=importlib.util.module_from_spec(spec);spec.loader.exec_module(archive)
    sys.addaudithook(offline)

def inspect(job):
    record,asof=job;payload=json.loads(Path(record['absolute_path']).read_bytes())
    has_ifrs=bool(payload.get('facts',{}).get('ifrs-full',{}).get('Revenue'))
    if has_ifrs:
        financial=ifrs_snapshot(payload,asof,'USD')
        rows,_=extract_rows(payload)
        q=ifrs_quarters(rows,'revenue',asof,'USD')
        parser='IFRS_RESEARCH_ONLY_V1'
    else:
        facts=archive.CompanyFacts(payload=payload)
        financial=facts.snapshot(asof,2)
        q=facts.quarters('revenue',asof,2).to_dict('records')
        share=facts.instant('shares',asof,2)
        if share is not None:
            financial.setdefault('shares',float(share.val));financial.setdefault('shares_date',str(share.end.date()))
            financial.setdefault('shares_filed',str(share.filed.date()))
        parser='FROZEN_ARCHIVED_USD_EXTRACTOR'
    financial=clean(financial)
    return {'source':{k:v for k,v in record.items() if k!='absolute_path'},'parser':parser,
            'snapshot':financial,'comparable_revenue_quarters':len(q),
            'latest_comparable_quarter':str(max((r['end'] for r in q),default=''))[:10],
            **classify(financial,asof,record['metadata']['revenue_currencies'])}

def prices(inputs,asof,symbols,windows):
    with (ROOT/'results/price-source-inventory.csv').open() as f:inventory=list(csv.DictReader(f))
    days={s:set() for s in symbols}
    for record in inventory:
        symbol=record['symbol']
        if symbol not in days:continue
        data=json.loads((inputs/record['path']).read_bytes())['chart']['result'][0]
        if data['meta']['symbol']!=symbol:continue
        quote=data['indicators']['quote'][0]
        for i,stamp in enumerate(data['timestamp']):
            d=datetime.fromtimestamp(stamp,timezone.utc).astimezone(ZoneInfo('America/New_York')).date().isoformat()
            if (d<=asof and d>=windows.get(symbol,'0000-01-01') and
                finite(quote['open'][i]) and finite(quote['close'][i]) and quote['close'][i]>0):days[symbol].add(d)
    return {s:{'latest':max(ds,default=''),'sessions':len(ds)} for s,ds in days.items()}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('inputs',type=Path);parser.add_argument('release',type=Path)
    parser.add_argument('--phase',choices=['04','05'],default='04')
    args=parser.parse_args();inputs=args.inputs.resolve();release=json.loads(args.release.read_bytes())
    sys.addaudithook(offline)
    block=release['snapshot']['markets']['US'];asof=block['macro']['marketAsOf']
    official_path=ROOT.parents[1]/'docs/qqq-holdings-20261222.json'
    official=json.loads(official_path.read_bytes())
    current={h['ticker']:h for h in official['holdings'] if h['securityTypeCode'] in ('COM','ADR','DRNY')}
    assert len(current)==101 and set(current)==set(block['macro']['researchPool']['latestQQQSymbols'])
    map_path=inputs/'public-missing-prices/sec-company-tickers.json'
    mapping={r['ticker']:int(r['cik_str']) for r in json.loads(map_path.read_bytes()).values()}
    windows={s['symbol']:s['acquire_from'] for s in json.loads((ROOT/'current-security-acquisition.json').read_text())['securities']}
    by_cik={};source_records=[];hash_cache={}
    for path in sorted(inputs.rglob('*_facts.json')):
        raw=path.read_bytes();sha=hashlib.sha256(raw).hexdigest()
        if sha in hash_cache:
            record={**hash_cache[sha],'path':path.relative_to(inputs).as_posix(),'absolute_path':str(path),
                    'file_symbol':path.name.removesuffix('_facts.json')}
        else:
            payload=json.loads(raw)
            try:cik=int(payload['cik'])
            except (KeyError,TypeError,ValueError):continue
            record={'path':path.relative_to(inputs).as_posix(),'absolute_path':str(path),
                    'file_symbol':path.name.removesuffix('_facts.json'),'cik':cik,
                    'entity_name':payload.get('entityName',''),'sha256':sha,'metadata':metadata(payload,asof)}
            hash_cache[sha]=record
        by_cik.setdefault(record['cik'],[]).append(record)
        source_records.append({k:v for k,v in record.items() if k!='absolute_path'})
    # Most recent revenue period/filing wins. Completeness is not a reason to
    # fall back to an older disclosure to make a stock pass.
    choices=choose_sources(current,mapping,by_cik)
    source=inputs/'Growth_Backtest_2016_2026_Reproducible/growth_backtest_2016_2026/us/fundamentals.py'
    unique={r['sha256']:r for r in choices.values()}
    inspected={}
    with ProcessPoolExecutor(max_workers=4,initializer=initialize,initargs=(str(source),)) as pool:
        for result in pool.map(inspect,[(r,asof) for r in unique.values()]):
            inspected[result['source']['sha256']]=result
    quote=prices(inputs,asof,current,windows)
    stocks={s['symbol']:s for s in block['stocks']}
    members={m['symbol']:m for m in block['macro']['researchPool']['members']}
    report=[];details={};followup=[]
    for symbol,holding in sorted(current.items()):
        stock=stocks.get(symbol);member=members.get(symbol,{})
        result=inspected.get(choices.get(symbol,{}).get('sha256'))
        f=result['snapshot'] if result else {};meta=result['source']['metadata'] if result else {}
        saved_formal_quote=formal_quote_available(stock,asof)
        quote_available=quote[symbol]['latest']==asof or saved_formal_quote
        risk=[]
        if quote[symbol]['latest']!=asof:
            risk.append('正式快照已有同日行情可重用；歷史快取仍缺中間區間' if saved_formal_quote else '缺指定收盤行情')
        if quote[symbol]['sessions']<252:risk.append('研究行情快取少於252個交易日')
        if result and not result['fields_and_age_ok']:risk.append(result['status'])
        if not result:risk.append('缺少匹配當前SEC身分的財報快取')
        if symbol in windows:risk.append('現行限定區間以外的歷史身分尚未驗證')
        risk.append('公告時鐘／三份財報／股別估值仍須正式驗證')
        pending=not stock
        row={'代號':symbol,'公司':holding['issuerName'],'名單日期':official['effectiveBusinessDate'],
             '檢查收盤':asof,'正式已接入':'是' if stock else '否',
             '最早參與收盤':member.get('eligibleAfter','既有標的'),
             '正式行情日':stock.get('priceDate','') if stock else '',
             '正式財報期末':stock.get('financial',{}).get('latest_period','') if stock else '',
             '正式三份財報狀態':stock.get('three_report_entry',{}).get('status','未提供') if stock else '尚未正式接入',
             '研究行情快取最新日':quote[symbol]['latest'],'研究行情有效日數':quote[symbol]['sessions'],
             '研究行情到指定收盤':'是' if quote[symbol]['latest']==asof else '否',
             '正式快照同日行情可重用':'是' if saved_formal_quote else '否',
             '指定收盤行情已有保存來源':'是' if quote_available else '否',
             'SEC身分CIK':mapping.get(symbol,''),'來源原始檔':result['source']['path'] if result else '',
             '來源SHA256':result['source']['sha256'] if result else '',
             '來源原代號':result['source']['file_symbol'] if result else '',
             '解析器':result['parser'] if result else '',
             '財報原始幣別':';'.join(meta.get('revenue_currencies',[])),
             '本輪計算幣別':'USD','匯率換算':'未換算',
             '快取已知最新營收期末':meta.get('latest_known_revenue_period',''),
             '快取已知最新營收申報日':meta.get('latest_known_revenue_filed',''),
             '可比季度數':result['comparable_revenue_quarters'] if result else 0,
             '可比季度最新期末':result['latest_comparable_quarter'] if result else '',
             '離線快照財報狀態':f.get('financial_status','missing_current_issuer_facts'),
             '離線快照TTM期末':f.get('latest_period',''),'離線最大來源申報日':f.get('max_input_filed',''),
             '營收TTM':f.get('revenue_ttm'),'TTM營收成長':f.get('revenue_growth'),
             '最新季度營收年增':f.get('quarterly_growth'),'營收成長加速度':f.get('growth_acceleration'),
             '營業利益率':f.get('operating_margin'),'營業現金流率':f.get('cfo_margin'),
             '離線股數':f.get('shares'),'離線股數日期':f.get('shares_date',''),
             '股數與行情股別已驗證':'未核准・仍須驗證',
             '離線必需欄位齊全':'是' if result and result['fields_complete'] else '否',
             '財報與股數均180天內':'是' if result and result['financial_fresh'] and result['shares_fresh'] else '否',
             '離線資料分類':result['status'] if result else '缺當前公司財報快取',
             '本輪欠缺欄位':';'.join(result['missing']) if result else '缺原始財報',
             '仍待處理':'；'.join(risk),'本報告產生正式進場資格':'否'}
        report.append(row)
        details[symbol]={'selection':choices.get(symbol,{}).get('path'),
                         'same_cik_company_facts_reuse_only':bool(result and result['source']['file_symbol']!=symbol),
                         'audit':result,'price_cache':quote[symbol],
                         'formal_admission_changed':False,'pending_formal':pending,
                         'saved_formal_quote_available':saved_formal_quote,'saved_close_quote_available':quote_available}
        if not quote_available:
            followup.append({'symbol':symbol,'category':'指定收盤行情缺口',
                             'target_period':asof,'source_to_check':'只補缺少交易日；先檢查正式快照與研究快取',
                             'reason':'研究快取僅到'+quote[symbol]['latest'],
                             'requests_executed':0,'formal_admission_approved':False})
        if not result or not result['fields_and_age_ok']:
            formal_f=stock.get('financial',{}) if stock else {}
            formal_complete=(formal_f.get('financial_status')=='ok' and
                             all(finite(formal_f.get(k)) for k in NUMERIC) and
                             all(formal_f.get(k) for k in DATED))
            followup.append({'symbol':symbol,'category':'研究原始財報缺口',
                             'target_period':meta.get('latest_known_revenue_period',''),
                             'source_to_check':'先核對已保存正式財報整份物件；不拼接不同期間欄位' if formal_complete else
                                               '同申報期間的官方原文／股別股數／幣別及公布時間',
                             'reason':result['status']+':'+ ';'.join(result['missing']) if result else '缺同CIK財報快取',
                             'requests_executed':0,'formal_admission_approved':False})
    out=ROOT/'results';name='QQQ_101_Latest_Data_Audit_20261224'
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(report[0]));writer.writeheader();writer.writerows(report)
    states={s:details[s]['audit'] for s in current}
    summary={'phase':args.phase+'_OFFLINE_FINANCIAL_AUDIT_COMPLETE','as_of_close':asof,
             'membership_as_of':official['effectiveBusinessDate'],'rows':len(report),
             'matched_issuer_facts':sum(v is not None for v in states.values()),
             'fields_complete_at_close':sum(bool(v and v['fields_complete']) for v in states.values()),
             'fields_and_age_ok_at_close':sum(bool(v and v['fields_and_age_ok']) for v in states.values()),
             'price_cache_at_close':sum(p['latest']==asof for p in quote.values()),
             'price_cache_behind_close':sum(p['latest']!=asof for p in quote.values()),
             'saved_formal_quote_reusable':sum(d['saved_formal_quote_available'] for d in details.values()),
             'saved_close_quote_available':sum(d['saved_close_quote_available'] for d in details.values()),
             'saved_close_quote_missing':sum(not d['saved_close_quote_available'] for d in details.values()),
             'fields_age_and_price_cache_ok':sum(bool(states[s] and states[s]['fields_and_age_ok'] and quote[s]['latest']==asof) for s in current),
             'formally_observed':sum(s in stocks for s in current),'pending_formal_onboarding':sum(s not in stocks for s in current),
             'formal_entries_changed':0,'production_changed':False,'performance_emitted':False,
             'provider_requests':0,'currency_conversion_performed':False,
             'snapshot_clock':'archived filing+2 calendar days; not announcement-clock approval',
             'warnings':['This audit checks saved inputs, not issuer latest-report completeness or actual buy qualification',
                         'Field completeness does not verify class shares, ADS ratios or market capitalization',
                         'Current roster and CIK do not approve historical ticker continuity'],
             'source_hashes':{'official_holdings':hashlib.sha256(official_path.read_bytes()).hexdigest(),
                              'release':hashlib.sha256(args.release.read_bytes()).hexdigest(),
                              'sec_tickers':hashlib.sha256(map_path.read_bytes()).hexdigest(),
                              'archived_extractor':hashlib.sha256(source.read_bytes()).hexdigest(),
                              'ifrs_adapter':hashlib.sha256((ROOT/'ifrs_adapter.py').read_bytes()).hexdigest(),
                              'freshness_rule_reference':hashlib.sha256((ROOT.parents[1]/'engine/rules.ts').read_bytes()).hexdigest()}}
    (out/(name+'.json')).write_text(json.dumps(clean({'summary':summary,'securities':details}),ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    with (out/f'phase-{args.phase}-followup-queue.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=['symbol','category','target_period','source_to_check','reason',
                                               'requests_executed','formal_admission_approved'])
        writer.writeheader();writer.writerows(followup)
    summary_name='phase-04-summary.json' if args.phase=='04' else f'phase-{args.phase}-audit-summary.json'
    (out/summary_name).write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
