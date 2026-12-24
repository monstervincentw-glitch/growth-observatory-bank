"""Current-only repairs with same-filing evidence; never mutates original facts."""
from pathlib import Path
import argparse,copy,hashlib,importlib.util,json,sys
from audit_current_financials import classify,clean
from inline_share_evidence import extract_cover_shares,extract_consolidated_common,local,text
from lxml import etree
import re

ROOT=Path(__file__).resolve().parent

def reconcile_total_cfo(payload):
    result=copy.deepcopy(payload);tags=result['facts']['us-gaap']
    left=tags.get('NetCashProvidedByUsedInOperatingActivitiesContinuingOperations',{}).get('units',{}).get('USD',[])
    right=tags.get('CashProvidedByUsedInOperatingActivitiesDiscontinuedOperations',{}).get('units',{}).get('USD',[])
    target=tags.setdefault('NetCashProvidedByUsedInOperatingActivities',{'units':{}}).setdefault('units',{}).setdefault('USD',[])
    key=lambda r:tuple(r.get(k) for k in ('start','end','accn','filed','form'))
    index={}
    for r in right:index.setdefault(key(r),[]).append(r)
    evidence=[]
    for a in left:
        matches=index.get(key(a),[])
        if not matches:continue
        if len({r['val'] for r in matches})!=1:raise ValueError('Conflicting same-filing discontinued CFO')
        b=matches[0];value=a['val']+b['val']
        existing=[r for r in target if key(r)==key(a)]
        if existing and any(r['val']!=value for r in existing):raise ValueError('Total CFO conflicts with same-filing components')
        if not existing:
            row=copy.deepcopy(a);row['val']=value;target.append(row)
            evidence.append({'start':a['start'],'end':a['end'],'accn':a['accn'],'filed':a['filed'],
                             'currency':'USD','continuing':a['val'],'discontinued':b['val'],'total':value,
                             'formula':'total operating cash flow = continuing + discontinued operating cash flow'})
    return result,evidence

def main():
    parser=argparse.ArgumentParser();parser.add_argument('inputs',type=Path);parser.add_argument('release',type=Path)
    parser.add_argument('--phases',default='06');parser.add_argument('--output-phase',default='06')
    args=parser.parse_args()
    def offline(event,args):
        if event=='socket.connect':raise RuntimeError('Current repair build forbids network access')
    sys.addaudithook(offline)
    out=ROOT/'results';plans=[json.loads((out/f'share-filing-plan-phase-{p}.json').read_bytes()) for p in args.phases.split(',')]
    plan={'asof':plans[0]['asof'],'members':[m for p in plans for m in p['members']]}
    release_bytes=args.release.read_bytes();release=json.loads(release_bytes)
    stocks={s['symbol']:s for s in release['snapshot']['markets']['US']['stocks']}
    reuse=json.loads((out/'published-financial-reuse-phase-05.json').read_bytes())
    audit=json.loads((out/'QQQ_101_Latest_Data_Audit_20261224.json').read_bytes())
    terms={}
    for phase in ('07','08'):
        p=out/f'equity-terms-phase-{phase}.json'
        if p.exists():
            terms.update({r['symbol']:r for r in json.loads(p.read_bytes()) if r.get('saved')})
    repairs={}
    notes={'DDOG':'Common Class A/B economic participation confirmed in Stockholders Equity note',
           'META':'Common A/B liquidation and dividend participation confirmed in EPS note; future Class C event is not applied',
           'WDAY':'Common A/B economic participation confirmed in Stockholders Equity note; cover amounts are reported approximately',
           'ABNB':'Use disclosed same-quarter consolidated common aggregate; do not add cover Class H held by a wholly owned subsidiary',
           'DASH':'A/B equal liquidation and dividend participation; cover reports zero Class C shares',
           'CMCSA':'Annual class terms confirm Class B converts share-for-share into Class A',
           'MSTR':'Current EPS note confirms A/B equal economic rights and one-for-one conversion; preferred stock excluded',
           'REGN':'Annual class terms confirm Class A converts share-for-share into common stock with otherwise identical rights',
           'SHOP':'Annual terms explicitly give Founder Share no economic rights; exclude that one voting-only share'}
    classes={'DDOG':['A','B'],'META':['A','B'],'WDAY':['A','B'],'DASH':['A','B','C'],
             'CMCSA':['A','B'],'MSTR':['A','B'],'REGN':['A','COMMON'],'SHOP':['A','B','FOUNDER']}
    for member in plan['members']:
        if not member.get('document_saved'):continue
        symbol=member['symbol'];f=member['filing'];path=args.inputs/member['document_path'];raw=path.read_bytes()
        if symbol=='ABNB':
            evidence=extract_consolidated_common(raw,member['cik'],symbol,member['period'],f['filingDate'],plan['asof'])
        else:
            evidence=extract_cover_shares(raw,member['cik'],symbol,member['period'],f['filingDate'],plan['asof'],classes[symbol])
            if symbol=='SHOP':
                founder=next(c for c in evidence['classes'] if c['class']=='FOUNDER')
                evidence['all_reported_share_instruments']=evidence['shares']
                evidence['shares']-=founder['shares'];evidence['excluded_non_economic_founder_shares']=founder['shares']
                evidence['share_basis']='ECONOMIC_CLASSES_A_AND_B_EXCLUDES_NON_ECONOMIC_FOUNDER_SHARE'
        if symbol in ('ABNB','CMCSA','REGN','SHOP'):
            term=terms.get(symbol)
            if not term or int(term['cik'])!=member['cik']:raise ValueError('Missing matching economic-rights source')
            term_raw=(args.inputs/term['path']).read_bytes();term_root=etree.HTML(term_raw)
            for e in list(term_root.iter()):
                if str(e.tag).lower() in ('ix:header','script','style') and e.getparent() is not None:e.getparent().remove(e)
            visible=' '.join(' '.join(term_root.itertext()).split())
            patterns={'ABNB':r'Class H common stock: All outstanding shares were held by our wholly.owned Host Endowment',
                      'CMCSA':r'Class B common stock can be converted, on a share for share basis, into Class A',
                      'REGN':r'rights and privileges identical to Common Stockholders',
                      'SHOP':r'no economic rights associated with the Founder Share'}
            if not re.search(patterns[symbol],visible,re.I):raise ValueError('Economic-rights evidence changed or missing')
            evidence['economic_rights_source']={'url':term['url'],'path':term['path'],
                                               'sha256':hashlib.sha256(term_raw).hexdigest(),
                                               'filing_date':term['filing']['filingDate']}
        base=reuse['securities'][symbol]
        financial=copy.deepcopy(base['financial'] if base.get('reuse') else audit['securities'][symbol]['audit']['snapshot'])
        if (financial['latest_period']!=member['period'] or financial['max_input_filed']!=f['filingDate']
            or int(audit['securities'][symbol]['audit']['source']['cik'])!=member['cik']):raise ValueError('Share source and current financial object are not the same reporting release')
        if financial.get('shares') is not None:raise ValueError('This phase only repairs missing shares')
        financial.update(shares=evidence['shares'],shares_date=evidence['shares_date'],shares_filed=f['filingDate'],
                         shares_accession=f['accessionNumber'],shares_rounded=evidence['rounded'])
        repairs[symbol]={'financial':financial,'classification':classify(financial,plan['asof'],['USD']),
                         'evidence':{**evidence,'source_url':member['document_url'],'source_sha256':hashlib.sha256(raw).hexdigest(),
                                     'accepted_at':f['acceptanceDateTime'],'economic_class_review':notes[symbol]},
                         'source_release_sha256':hashlib.sha256(release_bytes).hexdigest(),
                         'repair_scope':'CURRENT_RESEARCH_ONLY_NO_HISTORICAL_FILL_OR_FORMAL_ENTRY'}
    source=args.inputs/'public-missing-prices/GEHC_facts.json';raw=source.read_bytes();payload=json.loads(raw)
    normalized,evidence=reconcile_total_cfo(payload)
    archived=args.inputs/'Growth_Backtest_2016_2026_Reproducible/growth_backtest_2016_2026/us/fundamentals.py'
    spec=importlib.util.spec_from_file_location('original_financial_repair',archived)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    financial=clean(mod.CompanyFacts(payload=normalized).snapshot(plan['asof'],2))
    repairs['GEHC']={'financial':financial,'classification':classify(financial,plan['asof'],['USD']),
                     'evidence':{'source_path':source.relative_to(args.inputs).as_posix(),'source_sha256':hashlib.sha256(raw).hexdigest(),
                                 'cfo_reconciliations':evidence},'repair_scope':'CURRENT_RESEARCH_ONLY_NO_HISTORICAL_FILL_OR_FORMAL_ENTRY'}
    report={'phase':args.output_phase+'_CURRENT_SHARE_AND_CFO_REPAIRS','as_of_close':plan['asof'],'repairs':repairs,
            'all_repair_fields_and_age_ok':all(r['classification']['fields_and_age_ok'] for r in repairs.values()),
            'financial_provider_requests_for_cached_CFO':0,'historical_events_changed':False,'formal_admission_changed':False,
            'valuation_class_and_corporate_action_gate':'Separate price/class/split check still required before formal valuation',
            'future_action_note':{'symbol':'META','effective_date':'2027-01-19','applied_to_20261223':False,
                                  'source':'Same pinned 2026 Q3 filing; future Class C recapitalization is recorded, not applied'}}
    (out/f'current-financial-repairs-phase-{args.output_phase}.json').write_text(json.dumps(clean(report),ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    print(json.dumps({k:v for k,v in report.items() if k!='repairs'},ensure_ascii=False,indent=2))
    print(json.dumps({s:{'shares':r['financial'].get('shares'),'cfo_margin':r['financial'].get('cfo_margin'),
                          'fields_and_age_ok':r['classification']['fields_and_age_ok']} for s,r in repairs.items()},indent=2))

if __name__=='__main__':main()
