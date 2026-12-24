"""Own-issuer, dimensionless inline facts only; preserve source filing dates."""
from datetime import date,timedelta
from decimal import Decimal
from lxml import etree
from dateutil.parser import parse as parse_date
import copy,re
from inline_share_evidence import local,text

CANONICAL={'RevenueFromContractWithCustomerExcludingAssessedTax','Revenues','SalesRevenueNet','SalesRevenueGoodsNet',
           'RevenueFromContractWithCustomerIncludingAssessedTax','OperatingIncomeLoss',
           'NetCashProvidedByUsedInOperatingActivities','PaymentsToAcquirePropertyPlantAndEquipment',
           'PaymentsToAcquireProductiveAssets','CashAndCashEquivalentsAtCarryingValue',
           'CommonStockSharesOutstanding','EntityCommonStockSharesOutstanding'}

def extract_rows(raw,cik,report,asof,extra_tags=()):
    if report['filingDate']>(date.fromisoformat(asof)-timedelta(days=2)).isoformat():raise ValueError('Unavailable filing')
    root=etree.HTML(raw,parser=etree.HTMLParser(no_network=True,recover=True))
    periods={parse_date(text(e)).date().isoformat() for e in root.iter() if (e.get('name') or '').lower()=='dei:documentperiodenddate'}
    if periods!={report['reportDate']}:raise ValueError('Document reporting date mismatch')
    contexts={e.get('id'):e for e in root.iter() if local(e.tag)=='context'}
    units={e.get('id'):[text(x).split(':')[-1] for x in e.iter() if local(x.tag)=='measure'] for e in root.iter() if local(e.tag)=='unit'}
    records={}
    for e in root.iter():
        if local(e.tag)!='nonfraction' or e.get('xsi:nil')=='true':continue
        name=e.get('name','')
        if ':' not in name:continue
        if name.split(':',1)[1] not in CANONICAL|set(extra_tags):continue
        unit=units.get(e.get('unitref'))
        if unit not in (['USD'],['shares']):continue
        ctx=contexts.get(e.get('contextref'))
        if ctx is None:continue
        ids=[text(x) for x in ctx.iter() if local(x.tag)=='identifier']
        if len(ids)!=1 or int(ids[0])!=cik:continue
        if any(local(x.tag) in ('explicitmember','typedmember') for x in ctx.iter()):continue
        starts=[text(x) for x in ctx.iter() if local(x.tag)=='startdate']
        ends=[text(x) for x in ctx.iter() if local(x.tag) in ('enddate','instant')]
        if len(ends)!=1 or len(starts)>1:continue
        end=ends[0];start=starts[0] if starts else None
        limit=report['filingDate'] if unit==['shares'] else report['reportDate']
        if end>limit or end>asof or start and start>end:continue
        transform=(e.get('format') or '').split(':')[-1]
        if transform not in ('','num-dot-decimal','numcommadot','numdotdecimal','fixed-zero','zerodash'):continue
        value=Decimal(0) if transform in ('fixed-zero','zerodash') else Decimal(re.sub(r'[,\s\u00a0]','',text(e)))
        value*=Decimal(10)**int(e.get('scale','0'))
        if e.get('sign')=='-':value=-value
        if not value.is_finite():raise ValueError('Nonfinite source value')
        taxonomy,tag=name.split(':',1)
        row={'taxonomy':taxonomy,'tag':tag,'unit':unit[0],'start':start,'end':end,'val':float(value),
             'filed':report['filingDate'],'accn':report['accessionNumber'],'form':report['form'],
             'source_fact_id':e.get('id'),'source_context_id':e.get('contextref'),
             'precision':0 if e.get('decimals')=='INF' else float(Decimal(10)**(-int(e.get('decimals','0'))))}
        key=(name,unit[0],start,end,report['accessionNumber'])
        if key in records:
            prior=records[key]
            if abs(prior['val']-row['val'])>(prior['precision']+row['precision'])/2:
                raise ValueError('Conflicting own-issuer facts: '+str(key))
            if prior['precision']<=row['precision']:continue
        records[key]=row
    return list(records.values())

def merge_canonical(payload,rows):
    result=copy.deepcopy(payload);evidence=[]
    for row in rows:
        if row['tag'] not in CANONICAL or row['taxonomy'] not in ('us-gaap','dei'):continue
        tag=result.setdefault('facts',{}).setdefault(row['taxonomy'],{}).setdefault(row['tag'],{'units':{}})
        values=tag.setdefault('units',{}).setdefault(row['unit'],[])
        key=lambda r:tuple(r.get(k) for k in ('start','end','accn','filed'))
        old=[r for r in values if key(r)==key(row)]
        if old and any(abs(r['val']-row['val'])>row.get('precision',0)/2 for r in old):
            raise ValueError('Saved facts differ from same filing inline source')
        if not old:
            values.append({k:row[k] for k in ('start','end','val','filed','accn','form')});evidence.append(row)
    return result,evidence

def alias_utility_revenue(payload,asof):
    result=copy.deepcopy(payload);tags=result['facts']['us-gaap']
    source=tags.get('RegulatedAndUnregulatedOperatingRevenue',{}).get('units',{}).get('USD',[])
    target=tags.setdefault('Revenues',{'units':{}}).setdefault('units',{}).setdefault('USD',[])
    evidence=[];minimum=(date.fromisoformat(asof)-timedelta(days=1100)).isoformat()
    key=lambda r:tuple(r.get(k) for k in ('start','end','accn','filed'))
    for row in source:
        if row['end']<minimum:continue
        old=[r for r in target if key(r)==key(row)]
        if old and any(r['val']!=row['val'] for r in old):raise ValueError('Revenue alias conflicts with same-filing total revenue')
        if not old:target.append(copy.deepcopy(row));evidence.append(row)
    return result,evidence
