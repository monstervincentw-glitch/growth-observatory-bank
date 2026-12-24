"""Reconcile current operating results to explicit non-operating disclosures.

Does not substitute pretax profit for operating profit or emit historical events.
TTM uses an annual period plus matching current YTD minus prior-year YTD.
"""
from pathlib import Path
from datetime import date,timedelta
import argparse,copy,hashlib,json,sys
from inline_statement_rows import extract_rows
from audit_current_financials import classify,clean

ROOT=Path(__file__).resolve().parent
PBT='IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest'
EXTRA={PBT,'OtherNonoperatingIncomeExpense','NonoperatingIncomeExpense','InterestIncomeExpenseNet',
       'InterestExpenseNonoperating','InterestExpense','CostOfRevenue','ResearchAndDevelopmentExpense',
       'SellingGeneralAndAdministrativeExpense','CostOfGoodsAndServicesSold','InvestmentIncomeNet'}

def operating_rows(rows,symbol,latest_period=None):
    groups={}
    for r in rows:
        if r['unit']!='USD' or not r.get('start'):continue
        key=tuple(r[k] for k in ('start','end','accn','filed','form'))
        groups.setdefault(key,{})[r['tag']]=r
    wanted=None
    if latest_period:
        annual=[r for r in rows if r['tag']==PBT and r.get('start') and r['end']<latest_period and
                350<=(date.fromisoformat(r['end'])-date.fromisoformat(r['start'])).days+1<=380]
        if not annual:raise ValueError('No current-window annual source')
        year=max(annual,key=lambda r:(r['end'],r['filed']))
        wanted={(year['start'],year['end']),((date.fromisoformat(year['end'])+timedelta(days=1)).isoformat(),latest_period),
                (year['start'],date.fromisoformat(latest_period).replace(year=date.fromisoformat(latest_period).year-1).isoformat())}
    result=[]
    for key,values in groups.items():
        if wanted and key[:2] not in wanted:continue
        if PBT not in values:continue
        needed=({'BKR':[PBT,'OtherNonoperatingIncomeExpense','InterestIncomeExpenseNet'],
                 'KLAC':['RevenueFromContractWithCustomerExcludingAssessedTax','CostOfRevenue','ResearchAndDevelopmentExpense',
                         'SellingGeneralAndAdministrativeExpense',PBT,'InterestExpenseNonoperating','OtherNonoperatingIncomeExpense'],
                 'ADP':['RevenueFromContractWithCustomerExcludingAssessedTax','CostOfGoodsAndServicesSold','SellingGeneralAndAdministrativeExpense',
                        PBT,'InterestExpense','NonoperatingIncomeExpense'],
                 'PCAR':[PBT,'InvestmentIncomeNet','OtherNonoperatingIncomeExpense']})[symbol]
        if not all(t in values for t in needed):continue
        v=lambda t:values[t]['val']
        if symbol=='BKR':
            op=v(PBT)-v('OtherNonoperatingIncomeExpense')-v('InterestIncomeExpenseNet')
            method='pretax minus signed other non-operating result minus signed net interest result'
        elif symbol=='KLAC':
            op=v('RevenueFromContractWithCustomerExcludingAssessedTax')-v('CostOfRevenue')-v('ResearchAndDevelopmentExpense')-v('SellingGeneralAndAdministrativeExpense')
            check=op-v('InterestExpenseNonoperating')+v('OtherNonoperatingIncomeExpense')
            if abs(check-v(PBT))>sum(values[t].get('precision',0) for t in needed)/2+1:
                raise ValueError('KLA operating-cost and pretax bridge does not reconcile')
            method='revenue minus cost of revenue, R&D, SG&A; independently reconciled to pretax and non-operating items'
        elif symbol=='ADP':
            op=v('RevenueFromContractWithCustomerExcludingAssessedTax')-v('CostOfGoodsAndServicesSold')-v('SellingGeneralAndAdministrativeExpense')
            check=op-v('InterestExpense')+v('NonoperatingIncomeExpense')
            if abs(check-v(PBT))>sum(values[t].get('precision',0) for t in needed)/2+1:
                raise ValueError('ADP operating-cost and pretax bridge does not reconcile')
            method='revenue minus total costs of revenues and SG&A; interest and other non-operating results reconciled separately'
        else:
            op=v(PBT)-v('InvestmentIncomeNet')-v('OtherNonoperatingIncomeExpense')
            method='pretax minus investment result and signed other non-operating result; financial-services business borrowing costs remain operating'
        result.append({'start':key[0],'end':key[1],'accn':key[2],'filed':key[3],'form':key[4],
                       'val':op,'method':method,'inputs':{t:values[t] for t in needed}})
    return result

def current_ttm(rows,latest_period):
    annual=[r for r in rows if 350<=(date.fromisoformat(r['end'])-date.fromisoformat(r['start'])).days+1<=380
            and r['end']<latest_period]
    if not annual:raise ValueError('No matching annual operating result')
    year=max(annual,key=lambda r:(r['end'],r['filed']))
    current_start=(date.fromisoformat(year['end'])+timedelta(days=1)).isoformat()
    now=[r for r in rows if r['start']==current_start and r['end']==latest_period]
    if not now:raise ValueError('Missing current matching YTD operating result')
    current=max(now,key=lambda r:r['filed'])
    prior_end=(date.fromisoformat(current['end']).replace(year=date.fromisoformat(current['end']).year-1)).isoformat()
    prior=[r for r in rows if r['start']==year['start'] and r['end']==prior_end]
    if not prior:raise ValueError('Missing exact prior-year matching YTD operating result')
    previous=max(prior,key=lambda r:r['filed'])
    return {'value':year['val']+current['val']-previous['val'],
            'start':(date.fromisoformat(previous['end'])+timedelta(days=1)).isoformat(),'end':current['end'],
            'max_filed':max(r['filed'] for r in [year,current,previous]),
            'formula':'FY + current matching YTD - prior-year matching YTD','inputs':[year,current,previous]}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('inputs',type=Path);parser.add_argument('--phase',choices=['10','11'],required=True)
    args=parser.parse_args();out=ROOT/'results'
    def offline(event,args):
        if event=='socket.connect':raise RuntimeError('Operating-result repair forbids network access')
    sys.addaudithook(offline)
    prior_phase='09' if args.phase=='10' else '10'
    result=json.loads((out/f'current-financial-repairs-phase-{prior_phase}.json').read_bytes())
    audit=json.loads((out/'QQQ_101_Latest_Data_Audit_20261224.json').read_bytes())
    plan=json.loads((out/f'report-plan-phase-{args.phase}.json').read_bytes());asof=plan['asof']
    for member in plan['members']:
        symbol=member['symbol'];rows=[];documents=[]
        for report in member['reports']:
            if not report.get('saved'):continue
            raw=(args.inputs/report['path']).read_bytes()
            rows+=extract_rows(raw,member['cik'],report,asof,EXTRA)
            documents.append({'url':report['url'],'path':report['path'],'sha256':hashlib.sha256(raw).hexdigest()})
        base=audit['securities'][symbol]['audit']['snapshot'];financial=copy.deepcopy(base)
        periods=operating_rows(rows,symbol,financial['latest_period'])
        ttm=current_ttm(periods,financial['latest_period'])
        financial.update(operating_income_ttm=ttm['value'],operating_margin=ttm['value']/financial['revenue_ttm'],
                         max_input_filed=max(financial['max_input_filed'],ttm['max_filed']))
        result['repairs'][symbol]={'financial':financial,'classification':classify(financial,asof,['USD']),
                                   'evidence':{'documents':documents,'operating_ttm':ttm,
                                               'definition':'Reported revenues/costs and explicitly identified non-operating components reconciled; not pretax substitution',
                                               'scope':'Only the three exact periods needed for current TTM; older comparative periods are not repaired'},
                                   'repair_scope':'CURRENT_RESEARCH_ONLY_NO_HISTORICAL_FILL_OR_FORMAL_ENTRY'}
    result['phase']=args.phase+'_CURRENT_OPERATING_RECONCILIATIONS'
    (out/f'current-financial-repairs-phase-{args.phase}.json').write_text(json.dumps(clean(result),ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    print(json.dumps({m['symbol']:{'operating_margin':result['repairs'][m['symbol']]['financial']['operating_margin'],
                                  'fields_and_age_ok':result['repairs'][m['symbol']]['classification']['fields_and_age_ok']} for m in plan['members']},indent=2))

if __name__=='__main__':main()
