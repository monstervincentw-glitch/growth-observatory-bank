"""Isolated IFRS research adapter with explicit currency and filing evidence.

No FX conversion, aggregate-class share inference, announcement-clock approval,
or production use. Missing quarters remain missing. Frozen inputs are untouched.
"""
from datetime import date, timedelta
import math

ALIASES = {
    'revenue': [('ifrs-full', 'Revenue')],
    'operating_income': [('ifrs-full', 'ProfitLossFromOperatingActivities')],
    'cfo': [('ifrs-full', 'CashFlowsFromUsedInOperatingActivities')],
    'shares': [('ifrs-full', 'NumberOfSharesOutstanding'),
               ('dei', 'EntityCommonStockSharesOutstanding')],
}
FORMS = {'10-K','10-K/A','10-Q','10-Q/A','20-F','20-F/A','40-F','40-F/A','6-K','6-K/A'}

class ConflictingFacts(ValueError):
    pass

def iso(value):
    return date.fromisoformat(value)

def extract_rows(payload):
    rows, rejected = [], []
    for metric, aliases in ALIASES.items():
        for priority, (taxonomy, tag) in enumerate(aliases):
            for unit, values in payload.get('facts',{}).get(taxonomy,{}).get(tag,{}).get('units',{}).items():
                for raw in values:
                    reason = None
                    if raw.get('form') not in FORMS:
                        reason = 'UNSUPPORTED_FORM'
                    elif (metric == 'shares' and unit != 'shares') or (metric != 'shares' and len(unit) != 3):
                        reason = 'UNSUPPORTED_UNIT'
                    try:
                        end, filed = iso(raw['end']), iso(raw['filed'])
                        start = iso(raw['start']) if raw.get('start') else None
                        value = float(raw['val'])
                        if (not math.isfinite(value) or not raw.get('accn') or
                                (start and start > end) or (metric != 'shares' and not start)):
                            reason = reason or 'INVALID_PERIOD_VALUE_OR_ACCESSION'
                    except (ValueError, TypeError, KeyError):
                        reason = reason or 'INVALID_PERIOD_VALUE_OR_ACCESSION'
                    if reason:
                        rejected.append({'metric':metric,'taxonomy':taxonomy,'tag':tag,
                                         'unit':unit,'reason':reason,'raw':raw})
                        continue
                    rows.append({'metric':metric,'taxonomy':taxonomy,'tag':tag,'priority':priority,
                                 'unit':unit,'start':start.isoformat() if start else None,
                                 'end':end.isoformat(),'filed':filed.isoformat(),'value':value,
                                 'accn':str(raw['accn']),'form':raw['form']})
    return rows, rejected

def known_rows(rows, metric, asof, currency='USD', lag_days=2):
    if lag_days < 0:
        raise ValueError('Negative filing lag is forbidden')
    day = iso(asof); cutoff = day-timedelta(days=lag_days)
    unit = 'shares' if metric == 'shares' else currency
    selected = [r for r in rows if r['metric']==metric and r['unit']==unit
                and iso(r['filed'])<=cutoff and iso(r['end'])<=day
                and iso(r['end'])>=day-timedelta(days=1100)]
    periods = {}
    for r in selected:
        periods.setdefault((r['start'],r['end']),[]).append(r)
    result = []
    for period, values in periods.items():
        latest = max(r['filed'] for r in values)
        candidates = [r for r in values if r['filed']==latest]
        # Conflicting same-date aggregate aliases need review, not silent priority.
        if len({r['value'] for r in candidates}) != 1:
            raise ConflictingFacts(f'{metric} {unit} {period}: conflicting same-date values')
        result.append(min(candidates,key=lambda r:(r['priority'],r['accn'])))
    return sorted(result,key=lambda r:(r['end'],r['start'] or ''))

def quarters(rows, metric, asof, currency='USD', lag_days=2):
    known = known_rows(rows,metric,asof,currency,lag_days)
    candidates = []
    for r in known:
        length = (iso(r['end'])-iso(r['start'])).days+1
        if 60<=length<=120:
            candidates.append({**r,'derived':False,'evidence':[r]})
    # Subtract only nested periods in the same filing and currency. A residual
    # half-year is never split into fabricated quarters.
    for total in known:
        for part in known:
            if total is part or total['accn'] != part['accn'] or total['unit'] != part['unit']:
                continue
            start = end = None
            if total['start']==part['start'] and total['end']>part['end']:
                start=(iso(part['end'])+timedelta(days=1)).isoformat();end=total['end']
            elif total['end']==part['end'] and total['start']<part['start']:
                start=total['start'];end=(iso(part['start'])-timedelta(days=1)).isoformat()
            if start and 60<=(iso(end)-iso(start)).days+1<=120:
                candidates.append({**total,'start':start,'end':end,
                                   'value':total['value']-part['value'],'derived':True,
                                   'filed':max(total['filed'],part['filed']),
                                   'evidence':[total,part]})
    periods = {}
    for r in candidates:
        periods.setdefault((r['start'],r['end']),[]).append(r)
    result=[]
    for period, values in periods.items():
        latest=max(r['filed'] for r in values);latest_rows=[r for r in values if r['filed']==latest]
        if len({r['value'] for r in latest_rows}) != 1:
            raise ConflictingFacts(f'{metric} {period}: direct and derived quarters disagree')
        result.append(min(latest_rows,key=lambda r:(r['derived'],r['priority'],r['accn'])))
    return sorted(result,key=lambda r:(r['end'],r['start']))

def snapshot(payload, asof, currency='USD', lag_days=2):
    rows,rejected=extract_rows(payload)
    result={'company':payload.get('entityName',''),'cik':payload.get('cik'),'asof':asof,
            'financial_currency':currency,'adapter':'IFRS_RESEARCH_ONLY_V1',
            'financial_status':'insufficient_quarterly_revenue',
            'production_admission_approved':False,'filing_lag_days':lag_days,
            'rejected_source_rows':len(rejected)}
    try:
        rev=quarters(rows,'revenue',asof,currency,lag_days)
        result['comparable_revenue_quarters']=len(rev)
        result['known_revenue_periods']=len(known_rows(rows,'revenue',asof,currency,lag_days))
        for metric in ('operating_income','cfo'):
            result[metric+'_known_periods']=len(known_rows(rows,metric,asof,currency,lag_days))
        shares=known_rows(rows,'shares',asof,currency,lag_days)
        if shares:
            share=max(shares,key=lambda r:(r['end'],r['filed']))
            result.update(shares=share['value'],shares_date=share['end'],shares_filed=share['filed'],
                          shares_accession=share['accn'])
        if len(rev)<8:
            return result
        rev=rev[-8:]
        if any(iso(b['start'])!=iso(a['end'])+timedelta(days=1) for a,b in zip(rev,rev[1:])):
            result['financial_status']='noncontiguous_quarterly_revenue'
            return result
        if any(r['value']<=0 for r in rev):
            result['financial_status']='nonpositive_quarterly_revenue'
            return result
        ttm=sum(r['value'] for r in rev[-4:]);prior=sum(r['value'] for r in rev[:4])
        qgrowth=rev[-1]['value']/rev[-5]['value']-1
        result.update(revenue_ttm=ttm,revenue_growth=ttm/prior-1,quarterly_growth=qgrowth,
                      growth_acceleration=qgrowth-(rev[-2]['value']/rev[-6]['value']-1),
                      latest_period=rev[-1]['end'],financial_age_days=(iso(asof)-iso(rev[-1]['end'])).days,
                      revenue_accessions='|'.join(dict.fromkeys(r['accn'] for r in rev)),
                      financial_status='ok')
        used=[e for r in rev for e in r['evidence']]
        ends={(r['start'],r['end']) for r in rev[-4:]}
        for metric,label in [('operating_income','operating_margin'),('cfo','cfo_margin')]:
            matched=[r for r in quarters(rows,metric,asof,currency,lag_days)
                     if (r['start'],r['end']) in ends]
            if len(matched)==4:
                result[metric+'_ttm']=sum(r['value'] for r in matched)
                result[label]=result[metric+'_ttm']/ttm
                used += [e for r in matched for e in r['evidence']]
        if shares:used.append(share)
        result['max_input_filed']=max(r['filed'] for r in used)
        return result
    except ConflictingFacts as error:
        result.update(financial_status='conflicting_source_facts',source_conflict=str(error))
        return result
