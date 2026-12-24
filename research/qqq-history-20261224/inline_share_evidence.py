"""Extract issuer/date/class-bound cover shares, including reported precision."""
from datetime import date,timedelta,datetime
from decimal import Decimal
from lxml import etree
from dateutil.parser import parse as parse_date
import re

def local(tag):return str(tag).lower().split('}')[-1].split(':')[-1]
def text(node):return ' '.join(''.join(node.itertext()).split())

def extract_cover_shares(raw,cik,symbol,period,filing_date,asof,expected_classes):
    if filing_date>(date.fromisoformat(asof)-timedelta(days=2)).isoformat():
        raise ValueError('Filing is unavailable at the pinned clock')
    root=etree.HTML(raw,parser=etree.HTMLParser(no_network=True,recover=True))
    contexts={e.get('id'):e for e in root.iter() if local(e.tag)=='context'}
    units={e.get('id'):[text(x).split(':')[-1] for x in e.iter() if local(x.tag)=='measure']
           for e in root.iter() if local(e.tag)=='unit'}
    document={}
    for e in root.iter():
        name=(e.get('name') or '').lower()
        if name in ('dei:documenttype','dei:documentperiodenddate','dei:tradingsymbol'):
            document.setdefault(name,set()).add(text(e))
    if document.get('dei:documenttype')!={'10-Q'}:raise ValueError('Expected current 10-Q document')
    periods={parse_date(v).date().isoformat() for v in document.get('dei:documentperiodenddate',[])}
    if periods!={period} or symbol not in document.get('dei:tradingsymbol',set()):
        raise ValueError('Document period or trading symbol mismatch')
    facts=[]
    for e in root.iter():
        if (e.get('name') or '').lower()!='dei:entitycommonstocksharesoutstanding':continue
        ctx=contexts.get(e.get('contextref'))
        if ctx is None:raise ValueError('Missing share context')
        identifiers=[text(x) for x in ctx.iter() if local(x.tag)=='identifier']
        if len(identifiers)!=1 or int(identifiers[0])!=cik:raise ValueError('Share context issuer mismatch')
        instants=[text(x) for x in ctx.iter() if local(x.tag)=='instant']
        if len(instants)!=1 or any(local(x.tag) in ('startdate','enddate') for x in ctx.iter()):
            raise ValueError('Shares must be an instant, not weighted-average duration')
        instant=date.fromisoformat(instants[0]).isoformat()
        if instant>asof or instant>filing_date or instant<period:
            raise ValueError('Share date is outside the reviewed current filing window')
        members=[x for x in ctx.iter() if local(x.tag)=='explicitmember']
        if len(members)!=1 or members[0].get('dimension','').split(':')[-1]!='StatementClassOfStockAxis':
            raise ValueError('Expected exactly one stock-class dimension')
        member=text(members[0]).split(':')[-1]
        match=re.fullmatch(r'(?:CommonClass|Class)([A-Z])(?:CommonStock)?Member',member)
        cls=match.group(1) if match else {'CommonStockMember':'COMMON','FounderShareMember':'FOUNDER'}.get(member)
        if not cls:raise ValueError('Unknown share class member')
        if units.get(e.get('unitref'))!=['shares']:raise ValueError('Share fact has the wrong unit')
        transformation=(e.get('format') or '').split(':')[-1]
        if transformation not in ('','num-dot-decimal','numcommadot','numdotdecimal','fixed-zero'):
            raise ValueError('Unsupported inline numeric transformation')
        value=Decimal(0) if transformation=='fixed-zero' else Decimal(re.sub(r'[,\s\u00a0]','',text(e)))
        scale=int(e.get('scale','0'));value*=Decimal(10)**scale
        if e.get('sign')=='-':value=-value
        if not value.is_finite() or value<0 or value!=value.to_integral_value():raise ValueError('Invalid outstanding share amount')
        decimals=e.get('decimals','INF')
        precision=1 if decimals=='INF' else max(1,10**(-int(decimals)))
        facts.append({'class':cls,'date':instant,'shares':int(value),
                      'reported_precision_shares':precision,'rounded':precision>1,
                      'fact_id':e.get('id'),'context_id':e.get('contextref'),
                      'tag':'dei:EntityCommonStockSharesOutstanding','scale':scale,
                      'decimals':decimals,'unit':'shares'})
    if not facts:raise ValueError('No cover share facts')
    latest=max(f['date'] for f in facts);chosen=[f for f in facts if f['date']==latest]
    classes={f['class'] for f in chosen}
    if classes!=set(expected_classes):raise ValueError('Incomplete or unexpected same-date share classes')
    unique=[]
    for cls in sorted(classes):
        values=[f for f in chosen if f['class']==cls]
        if len({f['shares'] for f in values})!=1:raise ValueError('Conflicting share facts for a class')
        unique.append(values[0])
    total=sum(f['shares'] for f in unique)
    if total<=0:raise ValueError('Nonpositive aggregate shares')
    return {'symbol':symbol,'cik':cik,'financial_period':period,'filed':filing_date,
            'shares_date':latest,'shares':total,'classes':unique,
            'rounded':any(f['rounded'] for f in unique),
            'maximum_rounding_uncertainty_shares':sum(f['reported_precision_shares']/2 for f in unique if f['rounded']),
            'share_basis':'ALL_REVIEWED_COMMON_ECONOMIC_CLASSES',
            'historical_events_approved':False,'entry_approved':False}

def extract_consolidated_common(raw,cik,symbol,period,filing_date,asof):
    """Use explicit common equity aggregate, without adding intra-group shares."""
    if filing_date>(date.fromisoformat(asof)-timedelta(days=2)).isoformat():raise ValueError('Unavailable filing')
    root=etree.HTML(raw,parser=etree.HTMLParser(no_network=True,recover=True))
    document={}
    for e in root.iter():
        name=(e.get('name') or '').lower()
        if name in ('dei:documenttype','dei:documentperiodenddate','dei:tradingsymbol'):
            document.setdefault(name,set()).add(text(e))
    if document.get('dei:documenttype')!={'10-Q'}:raise ValueError('Expected current 10-Q document')
    periods={parse_date(v).date().isoformat() for v in document.get('dei:documentperiodenddate',[])}
    if periods!={period} or symbol not in document.get('dei:tradingsymbol',set()):
        raise ValueError('Document period or trading symbol mismatch')
    contexts={e.get('id'):e for e in root.iter() if local(e.tag)=='context'}
    units={e.get('id'):[text(x).split(':')[-1] for x in e.iter() if local(x.tag)=='measure'] for e in root.iter() if local(e.tag)=='unit'}
    candidates=[]
    for e in root.iter():
        if (e.get('name') or '').lower()!='us-gaap:commonstocksharesoutstanding':continue
        ctx=contexts.get(e.get('contextref'))
        if ctx is None:continue
        ids=[text(x) for x in ctx.iter() if local(x.tag)=='identifier']
        days=[text(x) for x in ctx.iter() if local(x.tag)=='instant']
        members=[x for x in ctx.iter() if local(x.tag)=='explicitmember']
        if len(ids)!=1 or int(ids[0])!=cik or days!=[period] or len(members)!=1:continue
        if any(local(x.tag) in ('typedmember','startdate','enddate') for x in ctx.iter()):continue
        if members[0].get('dimension','').split(':')[-1]!='StatementEquityComponentsAxis' or text(members[0]).split(':')[-1]!='CommonStockMember':continue
        if units.get(e.get('unitref'))!=['shares']:raise ValueError('Aggregate common unit mismatch')
        value=Decimal(re.sub(r'[,\s\u00a0]','',text(e)))*(Decimal(10)**int(e.get('scale','0')))
        if e.get('sign')=='-':value=-value
        if not value.is_finite() or value<=0 or value!=value.to_integral_value():raise ValueError('Invalid common equity aggregate')
        decimals=e.get('decimals','INF');precision=1 if decimals=='INF' else max(1,10**(-int(decimals)))
        candidates.append({'shares':int(value),'fact_id':e.get('id'),'context_id':e.get('contextref'),'reported_precision_shares':precision})
    if not candidates or len({x['shares'] for x in candidates})!=1:raise ValueError('Missing or conflicting consolidated common aggregate')
    chosen=candidates[0]
    return {'symbol':symbol,'cik':cik,'financial_period':period,'filed':filing_date,'shares_date':period,
            'shares':chosen['shares'],'rounded':chosen['reported_precision_shares']>1,
            'share_basis':'REPORTED_CONSOLIDATED_COMMON_STOCK_EQUITY_COMPONENT',
            'aggregate_fact':chosen,'entry_approved':False,'historical_events_approved':False}
