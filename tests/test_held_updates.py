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
