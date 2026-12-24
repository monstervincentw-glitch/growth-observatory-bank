"""Once-daily issuer membership audit; failures never remove an instrument."""
import copy
from datetime import datetime, timedelta
import hashlib
import json
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
from shared.pool_membership import CONTRACT, POLICY, pool_version, SELECTION_POLICY, enable_qqq_selection

SOURCE='https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/QQQ/holdings/fund?idType=ticker&interval=monthly&productType=ETF'
TICKERS='https://www.sec.gov/files/company_tickers.json'
NY=ZoneInfo('America/New_York')

def fetch_json(url):
    with urlopen(Request(url,headers={'User-Agent':'GrowthObservatory/1.0 personal research'}),timeout=25) as r:
        raw=r.read(2_000_001)
    if len(raw)>2_000_000:raise ValueError('Membership source too large')
    return json.loads(raw)

def parse_holdings(payload,instant):
    at=datetime.fromisoformat(instant.replace('Z','+00:00'))
    day=at.astimezone(NY).date()
    source_day=datetime.fromisoformat(payload['effectiveBusinessDate']).date()
    rows=payload['holdings']
    if (payload.get('cusip')!='QQQ' or payload.get('totalNumberOfHoldings')!=len(rows)
            or source_day>day or (day-source_day).days>7):
        raise ValueError('QQQ source identity, date or completeness invalid')
    stocks=[r for r in rows if r.get('securityTypeCode') in ('COM','ADR','DRNY')]
    names=[r.get('ticker') for r in stocks]
    weights=[r.get('percentageOfTotalNetAssets') for r in stocks]
    if (not 95<=len(stocks)<=120 or len(set(names))!=len(names)
            or any(not isinstance(s,str) or not s or len(s)>12 for s in names)
            or any(not r.get('issuerName') or r.get('currency')!='USD' for r in stocks)
            or any(type(w) not in (int,float) or w<=0 for w in weights)
            or not 95<=sum(weights)<=102):
        raise ValueError('QQQ equity batch incomplete')
    return source_day.isoformat(),stocks

def audit_qqq(snapshot,instant,loader=None,ticker_loader=None):
    prior=snapshot['markets']['US']['macro'].get('researchPool')
    at=datetime.fromisoformat(instant.replace('Z','+00:00'))
    day=at.astimezone(ZoneInfo('Asia/Taipei')).date()
    if prior and prior.get('checkedAt') and datetime.fromisoformat(prior['checkedAt'].replace('Z','+00:00')).astimezone(ZoneInfo('Asia/Taipei')).date()==day:
        if prior.get('selectionPolicy')==SELECTION_POLICY or not prior.get('latestQQQSymbols'):return None
        result=copy.deepcopy(snapshot)
        block=result['markets']['US']
        enable_qqq_selection(block['macro']['researchPool'],instant)
        block['macro']['poolCheck'].update(currentCount=len(prior['latestQQQSymbols']),
            scope='當期QQQ股票成分；原股票保留池外追蹤',ruleReference='shared/pool_membership.py:qqq-current-v1')
        result['generatedAt']=instant
        return result
    result=copy.deepcopy(snapshot)
    base=set(CONTRACT['baselineSymbols']['US'])
    pool=copy.deepcopy(prior) if prior else {'schema':1,'policy':POLICY,'members':[],'observationSymbols':sorted(base)}
    pool.update(checkedAt=instant,sourceUrl=SOURCE,sourceError=None)
    try:
        payload=(loader or (lambda:fetch_json(SOURCE)))()
        source_day,stocks=parse_holdings(payload,instant)
        if prior and source_day<prior.get('sourceAsOf',''):raise ValueError('QQQ source date rollback')
        existing={m['symbol']:m for m in pool['members']}
        needed=[r for r in stocks if r['ticker'] not in base and not existing.get(r['ticker'],{}).get('cik')]
        master={}
        if needed:
            try:
                data=(ticker_loader or (lambda:fetch_json(TICKERS)))()
                master={r['ticker']:int(r['cik_str']) for r in data.values()}
            except Exception:
                pool['identityWarning']='部分 SEC 公司身分待核對；不影響股票池納入'
        next_day=at.astimezone(NY).date()+timedelta(days=1)
        while next_day.weekday()>4:next_day+=timedelta(days=1)
        for r in stocks:
            symbol=r['ticker']
            if symbol in base:continue
            m=existing.setdefault(symbol,{'symbol':symbol,'name':r['issuerName'],'source':'Invesco QQQ',
                'sourceAsOf':source_day,'firstSeenAt':instant,'eligibleAfter':next_day.isoformat(),
                'status':'pending','reasons':['行情、財報與交易資格尚待驗證']})
            m.update(inLatestQQQ=True,sourceAsOf=source_day,weight=r['percentageOfTotalNetAssets'])
            if symbol in master:m['cik']=master[symbol]
        latest={r['ticker'] for r in stocks}
        for m in existing.values():m['inLatestQQQ']=m['symbol'] in latest
        pool.update(members=sorted(existing.values(),key=lambda m:m['symbol']),
            sourceAsOf=source_day,verifiedAt=instant,latestQQQSymbols=sorted(latest),
            sourceHash=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest())
    except Exception as exc:
        pool['sourceError']=type(exc).__name__
    if pool.get('latestQQQSymbols'):enable_qqq_selection(pool,instant)
    pool['version']=pool_version(base|{m['symbol'] for m in pool['members']})
    block=result['markets']['US']
    pool['observationSymbols']=sorted(s['symbol'] for s in block['stocks'])
    block['macro']['researchPool']=pool
    block['macro']['poolCheck']={'schema':1,'status':'SOURCE_FAILED' if pool['sourceError'] else 'QQQ_SYNCED',
        'checkedAt':instant,'verifiedAt':pool.get('verifiedAt'),'source':SOURCE,'sourceAsOf':pool.get('sourceAsOf'),
        'ruleReference':'shared/pool_membership.py:qqq-current-v1','scope':'當期QQQ股票成分；原股票保留池外追蹤','automaticMembershipEnabled':True,'applied':not bool(pool['sourceError']),
        'currentCount':len(pool.get('latestQQQSymbols',[])),'sourceCount':len(pool.get('latestQQQSymbols',[])),
        'changes':[],'limitation':'新標的依首次觀測後的交易日參與選股；資料不足不產生買入訊號。'}
    result['generatedAt']=instant
    return result
