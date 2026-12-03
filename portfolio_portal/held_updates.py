"""Held-only collector: closes, filings and macro are independently published.

All account data stay in the original owner-only workbook. Research ranks are
optional seed data and never a prerequisite for valuation or risk review.
"""
from copy import deepcopy
from datetime import datetime,date,timedelta,timezone
from pathlib import Path
from urllib.parse import urlencode,quote
from zoneinfo import ZoneInfo
import hashlib,json,os,subprocess,tempfile,time
import requests
from core import compute_account
from request_guard import RequestGuard,Deferred
from private_publication import read,write,collector_lock

ROOT=Path(__file__).resolve().parents[1]
UTC=timezone.utc
TW_FEEDS=('https://openapi.twse.com.tw/v1/opendata/t187ap06_L_ci','https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap06_O_ci',
          'https://openapi.twse.com.tw/v1/opendata/t187ap04_L','https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O')

def stamp():return datetime.now(UTC).isoformat()
def active(records):return [p for p in records['portfolios'] if str(p.get('archived') or '').lower()!='true']
def latest_close(market,clock=None):
    from nav_recovery import sessions
    local=(clock or datetime.now(UTC)).astimezone(ZoneInfo('America/New_York' if market=='US' else 'Asia/Taipei'))
    day=local.date() if local.hour>=(17 if market=='US' else 16) else local.date()-timedelta(days=1)
    valid=sessions((day-timedelta(days=14)).isoformat(),day.isoformat(),market)
    if not valid:raise ValueError('No completed session')
    return valid[-1]

def universe(records,targets):
    from nav_recovery import sessions
    held={};needed={}
    for p in active(records):
        market=p['market'];pid=p['id'];tx=[t for t in records['transactions'] if t['portfolio_id']==pid]
        account=compute_account(tx,pid)
        held.setdefault(market,set()).update(account['positions'])
        dates={r['date'] for r in records['nav'] if r['portfolio_id']==pid}
        starts=[str(t['trade_date']) for t in tx if t['action'].upper()=='DEPOSIT']
        if not starts:continue
        for day in sessions(min(starts),targets[market],market):
            if day in dates:continue
            old=compute_account([t for t in tx if str(t.get('trade_date') or t.get('at','')[:10])<=day],pid)
            for symbol in old['positions']:needed.setdefault((market,symbol),set()).add(day)
    for market,symbols in held.items():
        for symbol in symbols:needed.setdefault((market,symbol),set()).add(targets[market])
    return held,needed

def empty_stock(market,symbol):
    return {'key':market+':'+symbol,'market':market,'symbol':symbol,'ticker':symbol if market=='US' else symbol+'.TW',
            'name':symbol,'marketEvent':None,'priceDate':'1970-01-01','close':None,'integrity':False,
            'financial':{'financial_status':'unavailable'},'evaluation':{'fundamentalReasons':[]},'history':[],'researchRank':None}

def seed_state(state,seed,held,targets):
    snapshot=deepcopy(state.get('snapshot') or {'markets':{}})
    for market in ('US','TW'):
        source=(seed or {}).get('markets',{}).get(market,{})
        old={s['symbol']:s for s in snapshot.get('markets',{}).get(market,{}).get('stocks',[])}
        bank={s['symbol']:s for s in source.get('stocks',[])}
        rows=[]
        for symbol in sorted(held.get(market,set())):
            row=deepcopy(old.get(symbol) or bank.get(symbol) or empty_stock(market,symbol))
            newer=bank.get(symbol)
            if newer:
                if newer.get('priceDate','')>row.get('priceDate','') and newer.get('integrity') and not newer.get('sourceError'):
                    for k in ('close','priceDate','priceSource','priceValidation'):row[k]=deepcopy(newer.get(k))
                if str(newer.get('financialObservedAt',''))>str(row.get('financialObservedAt','')):
                    for k in ('financial','financialObservedAt','evaluation','three_report_entry'):row[k]=deepcopy(newer.get(k))
                row['cik']=newer.get('cik',row.get('cik'));row['ticker']=newer.get('ticker',row['ticker'])
            row['researchRank']=None;rows.append(row)
        prior=snapshot.get('markets',{}).get(market,{})
        macro=deepcopy(prior.get('macro') or source.get('macro') or {'decision':'unknown','categoryStates':{'rates':None,'conditions':None,'inflation':None}})
        snapshot.setdefault('markets',{})[market]={'stocks':rows,'macro':macro,'marks':{},'signalAt':None}
    snapshot['generatedAt']=stamp();return snapshot

def node_job(job):
    from pipeline_worker import ensure_node
    with tempfile.TemporaryDirectory(prefix='held-inputs-') as folder:
        source=Path(folder)/'input.json';target=Path(folder)/'output.json'
        source.write_text(json.dumps(job));source.chmod(0o600)
        r=subprocess.run([ensure_node(),'--max-old-space-size=192',str(ROOT/'engine/held-inputs.mjs'),str(source),str(target)],
                         cwd=ROOT,env={**os.environ,'NODE_USE_ENV_PROXY':'1'},capture_output=True,text=True,timeout=120)
        if r.returncode or not target.exists():raise RuntimeError('Held input adapter failed')
        out=json.loads(target.read_text())
        if out.get('error'):
            if out.get('retryAfter'):
                response=requests.Response();response.status_code=429;response.headers['Retry-After']=str(out['retryAfter'])
                error=requests.HTTPError('Macro provider cooldown',response=response);error.networkRequests=out.get('requests',0);raise error
            raise ValueError(out['error'])
        return out

def parse_prices(data,market,ticker,end):
    result=data.get('chart',{}).get('result') or []
    if len(result)!=1:raise ValueError('No daily quotes')
    x=result[0];meta=x.get('meta',{});currency='USD' if market=='US' else 'TWD'
    if meta.get('symbol')!=ticker or meta.get('currency')!=currency:raise ValueError('Quote identity/currency mismatch')
    zone=ZoneInfo('America/New_York' if market=='US' else 'Asia/Taipei')
    closes=x['indicators']['quote'][0]['close'];rows={}
    for n,t in enumerate(x.get('timestamp',[])):
        day=datetime.fromtimestamp(t,zone).date().isoformat();price=closes[n]
        if day<=end and isinstance(price,(int,float)) and price>0 and price<float('inf'):
            rows[day]={'close':price,'source':'Yahoo daily close','currency':currency}
    # A split crossing a missing historical row needs a ledger reconciliation,
    # never adjusted historical prices against unadjusted share quantities.
    split_days=[datetime.fromtimestamp(int(t),zone).date().isoformat() for t in x.get('events',{}).get('splits',{})]
    return rows,split_days

def official_tw_closes(state,snapshot,targets,guard,session,slot):
    from taiwan_capture import SOURCE,merge_quotes
    day=targets['TW'];stocks=snapshot['markets']['TW']['stocks']
    needed=[s for s in stocks if s.get('ticker','').endswith('.TWO') and day not in state.get('prices',{}).get('TW:'+s['symbol'],{})]
    if not needed:return
    symbols={s['symbol']for s in needed}
    def fetch():return [r for r in guard.network(session,SOURCE) if str(r.get('SecuritiesCompanyCode','')).strip()in symbols]
    try:
        signature=hashlib.sha256('|'.join(sorted(symbols)).encode()).hexdigest()[:12]
        rows=guard.call('TW:official-close:'+day+':'+str(slot)+':'+signature,fetch)
        batch=merge_quotes(needed,[],None,rows,day,stamp())
        for symbol,p in batch['quotes'].items():
            state.setdefault('prices',{}).setdefault('TW:'+symbol,{})[day]={'close':p['close'],'source':p['source'],'currency':'TWD'}
    except Exception:pass

def fetch_quotes(state,snapshot,needed,batches,guard,session):
    cache=state.setdefault('prices',{});pending=[]
    for (market,symbol),days in sorted(needed.items()):
        target=max(days);key=market+':'+symbol
        prices=cache.setdefault(key,{})
        stock=next((s for s in snapshot['markets'][market]['stocks'] if s['symbol']==symbol),empty_stock(market,symbol))
        if stock.get('integrity') and not stock.get('sourceError') and stock.get('priceDate')==target:
            prices.setdefault(target,{'close':stock['close'],'currency':'USD' if market=='US' else 'TWD','source':'saved verified close'})
        batch=batches.get(market,{})
        q=batch.get('quotes',{}).get(symbol,{})
        if batch.get('day')==target and q.get('priceDate')==target and q.get('currency')==('USD' if market=='US' else 'TWD'):
            try:
                if 0<float(q.get('close',0))<float('inf'):prices.setdefault(target,{'close':q['close'],'currency':q['currency'],'source':q.get('source','shared captured close')})
            except (TypeError,ValueError):pass
        missing=sorted(d for d in days if d not in prices)
        if missing and not stock.get('marketEvent'):
            ticker=stock['ticker'];start=missing[0]
            url='https://query1.finance.yahoo.com/v8/finance/chart/'+quote(ticker,safe='')+'?'+urlencode({
                'period1':int(datetime.fromisoformat(start+'T00:00:00+00:00').timestamp()),
                'period2':int(datetime.fromisoformat(target+'T00:00:00+00:00').timestamp())+172800,
                'interval':'1d','events':'div,splits'})
            try:
                def fetch():
                    rows,splits=parse_prices(guard.network(session,url),market,ticker,target)
                    if splits and any(d<max(splits) for d in missing):raise ValueError('Corporate action requires dated ledger reconciliation')
                    prices.update(rows)
                    if any(d not in rows for d in missing):raise ValueError('Requested daily closes incomplete')
                    return rows
                prices.update(guard.call('quote:'+key+':'+target+':'+hashlib.sha256('|'.join(missing).encode()).hexdigest()[:8],fetch))
            except Exception as error:pending.append({'market':market,'symbol':symbol,'reason':type(error).__name__})
        if target not in prices:pending.append({'market':market,'symbol':symbol,'reason':'MISSING_CLOSE'})
    return list({(r['market'],r['symbol']):r for r in pending}.values())

def apply_prices(state,snapshot,targets):
    for market,block in snapshot['markets'].items():
        target=targets[market];block['macro']['marketAsOf']=target
        for stock in block['stocks']:
            if stock.get('integrity') and not stock.get('sourceError') and stock.get('priceDate')==target and stock.get('close'):
                state.setdefault('prices',{}).setdefault(market+':'+stock['symbol'],{}).setdefault(target,{'close':stock['close'],'source':stock.get('priceSource') or 'saved verified close','currency':'USD' if market=='US' else 'TWD'})
            p=state.get('prices',{}).get(market+':'+stock['symbol'],{}).get(target)
            ok=bool(p and not stock.get('marketEvent'))
            stock['integrity']=ok;stock['sourceError']=None if ok else '持股當日收盤價待補'
            if ok:stock.update(close=p['close'],priceDate=target,priceSource=p['source'])
            stock['priceValidation']={'cutoff':stock['priceDate'],'mode':'held_close','validatedAt':stamp()}
        missing=[s['symbol'] for s in block['stocks'] if not s['integrity']]
        block['macro']['marketComplete']=not missing
        block['macro']['quoteCoverage']={'status':'PARTIAL' if missing else 'COMPLETE','updated':len(block['stocks'])-len(missing),'retained':len(missing),'affected':missing}
        block['heldStatus']={**block.get('heldStatus',{}),'valuationDate':target,'pricePending':missing,'financialPending':[s['symbol']for s in block['stocks']if s.get('financialPending')],
                             'financialCheckedAt':max((s.get('financialCheckedAt','')for s in block['stocks']),default=None),
                             'fundingCheckedAt':state.get('funding',{}).get(market,{}).get('at')}
    return snapshot

def filing_key(submissions):
    r=submissions.get('filings',{}).get('recent',{})
    eligible=[(str(r['filingDate'][i]),str(r['accessionNumber'][i]),str(form))
              for i,form in enumerate(r.get('form',[])) if form in ('10-Q','10-Q/A','10-K','10-K/A','20-F','20-F/A','40-F','6-K')]
    if not eligible:raise ValueError('No published financial filing metadata')
    return max(eligible)

def refresh_financial(state,snapshot,targets,guard,session,transform=node_job,slot="daily"):
    slot=str(slot)
    checked=state.setdefault('financialChecks',{});tw_versions=None;tw_error=None
    tw_stocks=snapshot['markets']['TW']['stocks']
    if tw_stocks:
        def versions():
            # Filter four common feeds immediately; share one response set across all held Taiwan tickers.
            from pipeline_worker import finance_versions
            symbols={s['symbol']for s in tw_stocks};income=[];notices=[]
            for index,url in enumerate(TW_FEEDS):
                payload=guard.network(session,url)
                selected=[r for r in payload if str(r.get('公司代號',r.get('SecuritiesCompanyCode',''))).strip() in symbols]
                (income if index<2 else notices).extend(selected)
            result=finance_versions(income)
            for symbol,v in result.items():
                relevant=[r for r in notices if str(r.get('公司代號',r.get('SecuritiesCompanyCode',''))).strip()==symbol
                          and any(k in str(r.get('主旨',r.get('主旨 ','')))for k in ('財報','財務報告','現金流量','重編'))]
                v['hasNotice']=bool(relevant)
                v['notice']=hashlib.sha256(json.dumps(relevant,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            return result
        try:tw_versions=guard.call('TW:filing-index:'+targets['TW']+':'+slot,versions)
        except Exception as e:tw_error=e
    for market,block in snapshot['markets'].items():
        for stock in block['stocks']:
            symbol=stock['symbol'];key=market+':'+symbol;prior=checked.get(key,{})
            try:
                if prior.get('day')==targets[market] and ((market=='US' and '-us-' not in slot) or prior.get('slot')==slot) and prior.get('complete'):
                    guard.metrics['cacheHits']+=1;stock['financialPending']=False;continue
                if market=='US':
                    cik=stock.get('cik')
                    if not cik:
                        mapping=guard.call('US:cik-map:'+targets[market],lambda:guard.network(session,'https://www.sec.gov/files/company_tickers.json'))
                        cik=next((r['cik_str']for r in mapping.values()if r['ticker']==symbol),None)
                        if not cik:raise ValueError('CIK unavailable')
                        stock['cik']=cik
                    code=str(cik).zfill(10)
                    meta=guard.call('US:filing:'+code+':'+targets[market]+(':'+slot if '-us-' in slot else ':daily'),lambda:filing_key(guard.network(session,'https://data.sec.gov/submissions/CIK'+code+'.json')))
                    token=meta[1]
                    f=stock['financial']
                    changed=prior.get('token')!=token if prior.get('token') else str(f.get('max_input_filed',''))<meta[0]
                    if f.get('financial_status')!='ok':changed=True
                    if changed:
                        def calculate():
                            facts=guard.network(session,'https://data.sec.gov/api/xbrl/companyfacts/CIK'+code+'.json')
                            asof=(datetime.now(UTC).astimezone(ZoneInfo('America/New_York')).date()+timedelta(days=2)).isoformat()
                            return transform({'kind':'financial','market':'US','facts':facts,'asof':asof})
                        out=guard.call('US:facts:'+code+':'+token,calculate)
                        stock['financial']=out['financial'];stock['financialObservedAt']=stamp()
                        stock.setdefault('evaluation',{})['fundamentalReasons']=out['reasons']
                else:
                    if tw_error:raise tw_error
                    version=tw_versions.get(symbol)
                    if not version:raise ValueError('Held financial version unavailable')
                    token=version['token']+'|'+version['notice']
                    changed=(prior.get('token')!=token) if prior.get('token') else (version['period']!=stock['financial'].get('latest_period') or version.get('hasNotice',False))
                    if stock['financial'].get('financial_status')!='ok':changed=True
                    if changed:
                        def calculate_tw():
                            base='https://api.finmindtrade.com/api/v4/data?'
                            query={'data_id':symbol,'start_date':(date.fromisoformat(targets[market])-timedelta(days=1400)).isoformat(),'end_date':targets[market]}
                            inc=guard.network(session,base+urlencode(query|{'dataset':'TaiwanStockFinancialStatements'}))['data']
                            cash=guard.network(session,base+urlencode(query|{'dataset':'TaiwanStockCashFlowsStatement'}))['data']
                            return transform({'kind':'financial','market':'TW','income':inc,'cash':cash,'asof':targets[market]})
                        out=guard.call('TW:financial:'+symbol+':'+token,calculate_tw)
                        stock['financial']=out['financial'];stock['financialObservedAt']=stamp()
                        stock.setdefault('evaluation',{})['fundamentalReasons']=out['reasons']
                checked[key]={'day':targets[market],'slot':slot,'token':token,'complete':True,'at':stamp()}
                stock['financialPending']=False;stock['financialCheckedAt']=checked[key]['at']
                if stock['financial'].get('latest_period'):
                    stock['financial']['financial_age_days']=(date.fromisoformat(targets[market])-date.fromisoformat(stock['financial']['latest_period'])).days
            except Exception as error:
                stock['financialPending']=True;stock['financialError']=type(error).__name__
        status=block['heldStatus'];status['financialPending']=[s['symbol'] for s in block['stocks'] if s.get('financialPending')]
        status['financialCheckedAt']=stamp()

def refresh_funding(state,snapshot,targets,seed,guard,transform=node_job,slot="daily"):
    for market,block in snapshot['markets'].items():
        if not block['stocks']:continue
        day=targets[market];bank=(seed or {}).get('markets',{}).get(market,{}).get('macro',{})
        cached=state.setdefault('funding',{}).get(market,{})
        try:
            def get():
                from pipeline_worker import macro_refresh_required
                if bank.get('marketAsOf','')>=day and not macro_refresh_required(bank) and bank.get('decision')in('red','non_red'):
                    return {'macro':deepcopy(bank),'requests':0}
                try:result=transform({'kind':'macro','market':market,'day':day})
                except Exception as error:
                    guard.metrics['networkRequests']+=getattr(error,'networkRequests',0);raise
                guard.metrics['networkRequests']+=result.get('requests',0)
                guard.metrics['cacheHits']+=result.get('cacheHits',0)
                from core import funding_decision
                if funding_decision(result.get('macro',{}))=='unknown':raise ValueError('Funding inputs incomplete')
                return result
            from pipeline_worker import macro_refresh_required
            reusable=bank.get('marketAsOf','')>=day and not macro_refresh_required(bank) and bank.get('decision')in('red','non_red')
            out={'macro':deepcopy(bank),'requests':0} if reusable else guard.call('funding:'+market+':'+day,get)
            macro=out['macro'];state['funding'][market]={'day':day,'macro':macro,'at':stamp()}
            block['macro'].update(deepcopy(macro));block['heldStatus']['fundingCheckedAt']=stamp()
            block['heldStatus'].pop('fundingError',None)
        except Exception as error:
            block['macro'].update(decision='unknown',categoryStates={'rates':None,'conditions':None,'inflation':None},scoreRange=[0,3])
            block['heldStatus']['fundingError']=type(error).__name__
        block['macro']['marketAsOf']=day
        block['macro']['marketComplete']=not block['heldStatus']['pricePending']
        block['signalAt']=stamp()

def shared_inputs(client):
    from research import BANK_SHEET_ID,load_from_sheet
    book=client.open_by_key(BANK_SHEET_ID)
    try:seed=load_from_sheet(client)['snapshot']
    except Exception:seed=None
    batches={}
    try:
        result=book.values_batch_get(['market_latest!A1:I3','market_quote_batches!A1:H1000'])['valueRanges']
        for row in result[0].get('values',[])[1:]:
            if len(row)>=9 and row[8]:batches[row[0]]=json.loads(row[8])
        for market in ('US','TW'):
            candidates=[(r[1],r[7],n)for n,r in enumerate(result[1].get('values',[])[1:],2)if len(r)>=8 and r[0]==market]
            if candidates:
                day,_,n=max(candidates)
                if day>batches.get(market,{}).get('day',''):
                    values=book.values_get(f'market_quote_batches!I{n}').get('values',[])
                    if values:batches[market]=json.loads(values[0][0])
    except Exception:pass
    return seed,batches

def trim_public_quote_cache(state,held):
    # Keep successful keys and retry counters while dropping unrelated public
    # rows. Persisting the full exchange feed for every slot would fill the book.
    symbols=set(held.get('TW',set()))
    for key,item in state.get('requests',{}).items():
        if key.startswith('TW:official-close:') and isinstance(item.get('value'),list):
            item['value']=[r for r in item['value'] if str(r.get('SecuritiesCompanyCode','')).strip()in symbols]

def recover_held_nav(store,records,state,targets):
    from nav_recovery import plan
    proposed=[];pending=[]
    def load(_day):
        return {'stocks':{key.split(':',1)[1]:{'bars':[{'date':d,'close':p['close']} for d,p in rows.items()]}
                          for key,rows in state.get('prices',{}).items() if key.startswith(current+':')}}
    for current in ('US','TW'):
        portfolios=[p for p in active(records) if p['market']==current]
        rows,missing=plan(portfolios,records['transactions'],records['nav'],targets[current],load,markets=(current,))
        # The existing Apps Script owns the newest US close. It already values
        # only holdings and does not depend on the research pool. Avoid a second writer.
        if current=='US':rows=[r for r in rows if r['session_date']<targets[current]]
        proposed.extend(rows);pending.extend({'market':current,'date':d} for d in missing)
    fresh=store.record_nav_batch(proposed,records)
    return {'added':len(fresh),'pending':pending,'status':'PENDING_PRICES' if pending else 'COMPLETE'}

def publish(store,state,snapshot,records,statuses):
    from showcase_projection import project
    state.update(schema=1,generatedAt=stamp(),snapshot=snapshot,statuses=statuses)
    # Projection is computed once here. Showcase endpoints only read this saved,
    # allowlisted payload and never fetch quotes or financial statements.
    state['showcase']=project(records,snapshot)
    state['revision']=hashlib.sha256(json.dumps([snapshot,statuses,records['nav']],sort_keys=True,default=str).encode()).hexdigest()[:16]
    write(store.book,state)

def run(client=None,store=None,clock=None,slot=None):
    from storage import PortfolioSheets,sheets_client
    from entry_basis import apply_official_baselines
    if client is None:client=sheets_client(json.loads(os.environ['GOOGLE_SERVICE_ACCOUNT_JSON']))
    if store is None:store=PortfolioSheets(client,os.environ['PRIVATE_PORTFOLIO_SHEET_ID'])
    with collector_lock() as acquired:
        if not acquired:return {'status':'BUSY','complete':False,'nextRetry':time.time()+60}
        records=store.read_snapshot()
        try:state=read(store.book)
        except Exception as error:
            # Do not overwrite corrupt/unreadable saved data. First publication is
            # allowed only when the table genuinely does not yet exist.
            from gspread.exceptions import WorksheetNotFound
            try:store.book.worksheet('private_update_state')
            except WorksheetNotFound:
                state={'schema':1};write(store.book,state,ensure=True)
            else:raise error
        targets={m:latest_close(m,clock) for m in ('US','TW')}
        held,needed=universe(records,targets)
        trim_public_quote_cache(state,held)
        from background_jobs import market_slot
        clock=clock or datetime.now(UTC)
        slot=slot or market_slot(clock) or clock.astimezone(ZoneInfo('Asia/Taipei')).date().isoformat()+'-startup'
        seed,batches=shared_inputs(client)
        snapshot=seed_state(state,seed,held,targets)
        apply_prices(state,snapshot,targets)
        for market,block in snapshot['markets'].items():
            for stock in block['stocks']:
                check=state.get('financialChecks',{}).get(market+':'+stock['symbol'],{})
                stock['financialPending']=not(check.get('complete') and check.get('day')==targets[market] and ((market=='US' and '-us-' not in str(slot)) or check.get('slot')==str(slot)))
            block['heldStatus']['financialPending']=[s['symbol'] for s in block['stocks'] if s['financialPending']]
            saved=state.get('funding',{}).get(market,{})
            if saved.get('day')!=targets[market]:
                block['macro'].update(decision='unknown',categoryStates={'rates':None,'conditions':None,'inflation':None},scoreRange=[0,3])
        guard=RequestGuard(state)
        before=dict(guard.metrics);statuses={}
        # Persist a stage lease before external work so cold starts cannot cause
        # unlimited retry bursts. A worker has one lock and one retry authority.
        stages=state.setdefault('stages',{})
        input_key=hashlib.sha256(json.dumps([targets,records['transactions'],sorted((m,sorted(v))for m,v in held.items())],sort_keys=True).encode()).hexdigest()[:12]
        prior_statuses=deepcopy(state.get('statuses',{}))
        def stage(name,work):
            key=str(slot)+':'+input_key+':'+name;control=stages.setdefault(key,{'attempts':0,'nextRetry':0})
            if control.get('complete'):
                statuses[name]=deepcopy(control.get('result') or prior_statuses.get(name) or {'status':'COMPLETE'});return True
            if time.time()<control['nextRetry'] or control['attempts']>=3:
                statuses[name]={'status':'DEFERRED','nextRetry':control['nextRetry']};return False
            control['attempts']+=1;control['nextRetry']=time.time()+(900 if control['attempts']==1 else 2700)
            write(store.book,state)
            try:work();return True
            except Exception as e:statuses[name]={'status':'FAILED','error':type(e).__name__};return False
        def official():
            official_tw_closes(state,snapshot,targets,guard,requests.Session(),slot)
            statuses['official_close']={'status':'COMPLETE'}
        stage('official_close',official)
        def prices():
            session=requests.Session()
            pending=fetch_quotes(state,snapshot,needed,batches,guard,session)
            apply_prices(state,snapshot,targets)
            nav=recover_held_nav(store,records,state,targets)
            statuses['prices']={'status':'PARTIAL' if pending or nav['pending'] else 'COMPLETE','pending':len(pending),'nav':nav}
        if all(all(d in state.get('prices',{}).get(m+':'+symbol,{})for d in days)for (m,symbol),days in needed.items()):
            apply_prices(state,snapshot,targets)
            nav=recover_held_nav(store,records,state,targets)
            statuses['prices']={'status':'PARTIAL' if nav['pending'] else 'COMPLETE','pending':0,'nav':nav}
        else:stage('prices',prices)
        if 'heldStatus' not in snapshot['markets']['US']:apply_prices(state,snapshot,targets)
        publish(store,state,snapshot,records,statuses)
        def financials():
            refresh_financial(state,snapshot,targets,guard,requests.Session(),slot=slot)
            pending=sum(len(b['heldStatus']['financialPending'])for b in snapshot['markets'].values())
            statuses['financial']={'status':'PARTIAL' if pending else 'COMPLETE','pending':pending}
        stage('financial',financials)
        publish(store,state,snapshot,records,statuses)
        def funding():
            refresh_funding(state,snapshot,targets,seed,guard,slot=slot)
            pending=sum(b['macro'].get('decision') not in ('red','non_red')for b in snapshot['markets'].values()if b['stocks'])
            statuses['funding']={'status':'PARTIAL' if pending else 'COMPLETE','pending':pending}
        from pipeline_worker import macro_refresh_required
        funding_cached=all(not b['stocks'] or ((seed or {}).get('markets',{}).get(m,{}).get('macro',{}).get('marketAsOf','')>=targets[m] and not macro_refresh_required(seed['markets'][m]['macro']) and seed['markets'][m]['macro'].get('decision')in('red','non_red')) for m,b in snapshot['markets'].items())
        if funding_cached:funding()
        else:stage('funding',funding)
        apply_prices(state,snapshot,targets)
        try:records['transactions']=apply_official_baselines(records['transactions'],records['baselines'])
        except Exception:statuses['baselines']={'status':'PENDING'}
        from monitor import portfolio_reviews
        events=portfolio_reviews(active(records),records['transactions'],snapshot,'held-'+str(state.get('revision','')))
        # Reuse one previously read transition set and one event history read.
        store.append_monitor_results(events)
        store.append_exit_transitions(events,history=records['transitions'])
        for key,control in stages.items():
            if key.startswith(str(slot)+':'):
                name=key.rsplit(':',1)[-1]
                if statuses.get(name,{}).get('status')=='COMPLETE':control.update(complete=True,nextRetry=0,result=deepcopy(statuses[name]))
        # Keep only bounded recent request keys; computed financials and prices
        # have separate persisted version caches and remain available.
        if len(state.get('requests',{}))>300:state['requests']=dict(list(state['requests'].items())[-300:])
        if len(stages)>40:state['stages']=dict(list(stages.items())[-40:])
        publish(store,state,snapshot,records,statuses)
        pending=[v.get('nextRetry',0) for v in state.get('requests',{}).values() if not v.get('complete') and v.get('attempts',0)<3]
        next_retry=max(time.time()+900,min(pending)) if pending else time.time()+900
        next_retry=max(next_retry,state.get('providerRetryAt',0),max(state.get('providerCooldowns',{}).values(),default=0))
        result={'status':'COMPLETE' if all(v.get('status')=='COMPLETE'for v in statuses.values())else'PARTIAL',
                'complete':all(v.get('status')=='COMPLETE'for v in statuses.values()),'nextRetry':next_retry,
                'market_dates':targets,'stages':statuses,'held_count':sum(map(len,held.values())),
                'requests':{k:guard.metrics[k]-before.get(k,0)for k in guard.metrics},'revision':state['revision']}
        print(json.dumps({'held_update':result},ensure_ascii=False),flush=True)
        return result
