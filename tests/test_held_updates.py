from pathlib import Path
import sys
from copy import deepcopy
from datetime import date
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'portfolio_portal'))
from held_updates import empty_stock,fetch_quotes,apply_prices,refresh_financial,recover_held_nav
from request_guard import RequestGuard
from monitor import portfolio_reviews
from core import compute_account,portfolio_value

DAY='2026-12-02'
def snapshot(symbols):
    return {'markets':{m:{'stocks':[empty_stock(m,s)for s in symbols.get(m,[])], 'macro':{'marketAsOf':DAY,'decision':'non_red','categoryStates':{'rates':False,'conditions':False,'inflation':False}}}for m in ('US','TW')}}

def test_unrelated_missing_quote_does_not_block_held_value_and_repeat_does_not_fetch():
    state={};snap=snapshot({'US':['MU']});guard=RequestGuard(state)
    batches={'US':{'day':DAY,'status':'PARTIAL_REFERENCE_QUOTES','quotes':{'MU':{'close':100,'priceDate':DAY,'currency':'USD'},'GTM':{'close':None}}}}
    session=Mock()
    for _ in range(2):
        assert fetch_quotes(state,snap,{('US','MU'):{DAY}},batches,guard,session)==[]
        apply_prices(state,snap,{'US':DAY,'TW':DAY})
    session.get.assert_not_called()
    account={'cash':0,'lots':{'MU':[{'quantity':2,'unit_cost':90}]},'realized':0}
    assert portfolio_value(account,snap['markets']['US'])['nav']==200

def test_failed_financial_metadata_retains_price_and_does_not_fetch_companyfacts():
    state={};snap=snapshot({'US':['MU']});stock=snap['markets']['US']['stocks'][0]
    stock.update(cik=723125,close=100,priceDate=DAY,integrity=True)
    apply_prices({'prices':{'US:MU':{DAY:{'close':100,'source':'test'}}}},snap,{'US':DAY,'TW':DAY})
    session=Mock();session.get.side_effect=RuntimeError('temporary failure')
    refresh_financial(state,snap,{'US':DAY,'TW':DAY},RequestGuard(state),session)
    assert stock['financialPending'] is True
    assert stock['close']==100 and stock['integrity']
    assert session.get.call_count==1
    assert 'submissions' in session.get.call_args.args[0]

def test_unchanged_us_filing_in_later_tw_slot_never_refetches_financials():
    state={};snap=snapshot({'US':['MU']});stock=snap['markets']['US']['stocks'][0]
    stock.update(cik=723125,financial={'financial_status':'ok','latest_period':'2026-09-30','max_input_filed':'2026-10-11'})
    apply_prices(state,snap,{'US':DAY,'TW':DAY})
    session=Mock();session.get.return_value.json.return_value={'filings':{'recent':{'form':['10-Q'],'filingDate':['2026-10-11'],'accessionNumber':['same']}}}
    transform=Mock(side_effect=AssertionError('unchanged facts must not be recalculated'))
    guard=RequestGuard(state)
    refresh_financial(state,snap,{'US':DAY,'TW':DAY},guard,session,transform,slot='tw-16:30')
    refresh_financial(state,snap,{'US':DAY,'TW':DAY},guard,session,transform,slot='tw-17:30')
    assert session.get.call_count==1
    transform.assert_not_called()
    assert not stock['financialPending']

def test_funding_red_is_reported_even_if_price_and_financials_are_pending():
    snap=snapshot({'US':['MU']});snap['markets']['US']['macro']['decision']='red'
    snap['markets']['US']['macro']['categoryStates']={'rates':True,'conditions':True,'inflation':False}
    stock=snap['markets']['US']['stocks'][0];stock['financialPending']=True
    tx=[{'id':'a-deposit','portfolio_id':'p','trade_date':DAY,'at':DAY,'action':'DEPOSIT','cash_amount':'1000'},
        {'id':'b','portfolio_id':'p','trade_date':DAY,'at':DAY,'action':'BUY','symbol':'MU','quantity':'2','price':'90','fee':'0'}]
    rows=portfolio_reviews([{'id':'p','market':'US','strategy':'A'}],tx,snap,'held',today=date(2026,12,3))
    assert rows[0]['status']=='觸發出場條件'
    assert '全球資金溫度' in rows[0]['reasons']

def test_us_newest_nav_has_one_writer_but_older_gaps_are_recovered():
    store=Mock();store.record_nav_batch.return_value=[]
    records={'portfolios':[{'id':'p','market':'US'}],'transactions':[],'nav':[]}
    with patch('nav_recovery.plan',side_effect=[([{'session_date':'2026-12-01'},{'session_date':DAY}],[]),([],[])]):
        recover_held_nav(store,records,{}, {'US':DAY,'TW':DAY})
    proposed=store.record_nav_batch.call_args.args[0]
    assert proposed==[{'session_date':'2026-12-01'}]

def test_full_collector_repeated_success_uses_persisted_results_without_source_requests():
    import held_updates,private_publication
    from datetime import datetime
    seed=snapshot({'US':['MU']})
    for block in seed['markets'].values():block['macro'].update(liveMacroPolicy='post-release-20261121',macro_vintage_date=DAY)
    seed['markets']['US']['stocks'][0].update(cik=723125,integrity=True,close=100,priceDate=DAY,financial={'financial_status':'ok','latest_period':'2026-09-30','max_input_filed':'2026-10-11'})
    records={'portfolios':[{'id':'p','market':'US','strategy':'A','created_at':DAY}],
             'transactions':[{'id':'a','portfolio_id':'p','trade_date':DAY,'at':DAY+'T09:00:00Z','action':'DEPOSIT','cash_amount':'1000'},
                             {'id':'b','portfolio_id':'p','trade_date':DAY,'at':DAY+'T10:00:00Z','action':'BUY','symbol':'MU','quantity':'2','price':'90','fee':'0'}],
             'nav':[{'portfolio_id':'p','date':DAY,'nav':'1020'}],'baselines':[],'transitions':[]}
    class Book:
        def __init__(self):self.rows=private_publication.encode({'schema':1})
        def values_get(self,*_):return {'values':self.rows}
        def values_update(self,*_,body,**__):self.rows=body['values']
    store=Mock();store.book=Book();store.read_snapshot.side_effect=lambda:deepcopy(records);store.record_nav_batch.return_value=[]
    session=Mock();session.get.return_value.json.return_value={'filings':{'recent':{'form':['10-Q'],'filingDate':['2026-10-11'],'accessionNumber':['same']}}}
    with patch.object(held_updates,'shared_inputs',return_value=(seed,{})),patch.object(held_updates,'latest_close',return_value=DAY),patch.object(held_updates.requests,'Session',return_value=session),patch('pipeline_worker.macro_refresh_required',return_value=False):
        first=held_updates.run(client=Mock(),store=store,slot='test-slot')
        second=held_updates.run(client=Mock(),store=store,slot='test-slot')
    assert first['complete'] and second['complete']
    assert first['requests']['networkRequests']==1 and second['requests']['networkRequests']==0
    assert session.get.call_count==1
    saved=private_publication.decode(store.book.rows)
    assert saved['showcase']['accounts'][0]['valuationAsOf']==DAY
    assert 'p' not in [a['key'] for a in saved['showcase']['accounts']]

def test_yahoo_cooldown_does_not_block_independent_funding_refresh():
    from held_updates import refresh_funding
    import time
    state={'providerRetryAt':time.time()+3600};snap=snapshot({'US':['MU']})
    apply_prices(state,snap,{'US':DAY,'TW':DAY})
    transform=Mock(return_value={'requests':1,'macro':{'decision':'non_red','categoryStates':{'rates':False,'conditions':False,'inflation':False}}})
    refresh_funding(state,snap,{'US':DAY,'TW':DAY},None,RequestGuard(state),transform)
    transform.assert_called_once()
    assert snap['markets']['US']['macro']['decision']=='non_red'

def test_one_official_otc_batch_fills_all_held_closes_and_then_avoids_yahoo():
    from held_updates import official_tw_closes
    state={};snap=snapshot({'TW':['1234','5678']})
    for stock in snap['markets']['TW']['stocks']:stock['ticker']=stock['symbol']+'.TWO'
    session=Mock();session.get.return_value.json.return_value=[{'SecuritiesCompanyCode':s,'Date':'115/12/02','Close':'100'}for s in ['1234','5678','9999']]
    guard=RequestGuard(state)
    official_tw_closes(state,snap,{'TW':DAY},guard,session,'slot')
    official_tw_closes(state,snap,{'TW':DAY},guard,session,'slot')
    pending=fetch_quotes(state,snap,{('TW',s):{DAY}for s in ['1234','5678']},{},guard,session)
    assert not pending and session.get.call_count==1
    assert all(r['SecuritiesCompanyCode']!='9999' for item in state['requests'].values()for r in item.get('value',[]))

def test_backfilled_nav_recalculates_next_return_without_changing_saved_nav():
    import threading
    from storage import PortfolioSheets,NAV_HEADERS
    from decimal import Decimal
    records={'portfolios':[{'id':'p'}], 'transactions':[{'id':'a','portfolio_id':'p','at':'2026-12-01','trade_date':'2026-12-01','action':'DEPOSIT','cash_amount':'1000'}],
             'nav':[dict(portfolio_id='p',date='2026-12-01',nav='1000',cash='1000',equity_value='0'),
                    dict(portfolio_id='p',date='2026-12-03',nav='1020',cash='1020',equity_value='0',daily_pnl='20',daily_return='0.02')]}
    class Nav:
        def __init__(self):self.rows=[NAV_HEADERS]+[[r.get(k,'')for k in NAV_HEADERS]for r in records['nav']];self.edits=[]
        def append_rows(self,rows,**_):self.rows.extend(rows)
        def get_all_values(self):return self.rows
        def batch_update(self,edits,**_):self.edits=edits
    store=PortfolioSheets.__new__(PortfolioSheets);store._lock=threading.RLock();store.nav_tab=Nav()
    added=store.record_nav_batch([dict(portfolio_id='p',session_date='2026-12-02',nav=1010,cash=1010,equity_value=0,source='test verified')],records)
    assert len(added)==1
    final=next(r for r in records['nav']if r['date']=='2026-12-03')
    assert final['nav']=='1020' and Decimal(final['daily_pnl'])==10
    assert abs(Decimal(final['daily_return'])-Decimal(10)/Decimal(1010))<Decimal('0.000000001')
    assert store.nav_tab.edits[0]['range']=='G3:I3'


def test_trimming_public_feed_preserves_success_and_retry_state():
    from held_updates import trim_public_quote_cache
    state={'requests':{'TW:official-close:day:slot':{'complete':True,'attempts':1,'nextRetry':0,'value':[{'SecuritiesCompanyCode':'1234'},{'SecuritiesCompanyCode':'9999'}]}}}
    trim_public_quote_cache(state,{'TW':{'1234'}})
    entry=state['requests']['TW:official-close:day:slot']
    assert entry['complete'] and entry['attempts']==1 and entry['nextRetry']==0
    assert entry['value']==[{'SecuritiesCompanyCode':'1234'}]
