"""Current-only issuer-scoped utility financial snapshots from saved 10-Qs."""
from pathlib import Path
import argparse,hashlib,importlib.util,json,sys,copy
from inline_statement_rows import extract_rows,merge_canonical,alias_utility_revenue
from audit_current_financials import classify,clean

ROOT=Path(__file__).resolve().parent

def main():
    parser=argparse.ArgumentParser();parser.add_argument('inputs',type=Path);args=parser.parse_args()
    def offline(event,args):
        if event=='socket.connect':raise RuntimeError('Utility repair forbids network access')
    sys.addaudithook(offline)
    out=ROOT/'results';plan=json.loads((out/'report-plan-phase-09.json').read_bytes());asof=plan['asof']
    previous=json.loads((out/'current-financial-repairs-phase-08.json').read_bytes());repairs=copy.deepcopy(previous['repairs'])
    source=args.inputs/'Growth_Backtest_2016_2026_Reproducible/growth_backtest_2016_2026/us/fundamentals.py'
    spec=importlib.util.spec_from_file_location('utility_archived',source);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    for symbol in ('AEP','EXC','XEL'):
        path=args.inputs/f'public-missing-prices/{symbol}_facts.json';raw=path.read_bytes();payload=json.loads(raw)
        lineage={'source_path':path.relative_to(args.inputs).as_posix(),'source_sha256':hashlib.sha256(raw).hexdigest()}
        if symbol=='XEL':
            normalized,rows=alias_utility_revenue(payload,asof)
            lineage.update(alias='RegulatedAndUnregulatedOperatingRevenue -> Revenues',alias_rows=rows)
        else:
            member=next(m for m in plan['members'] if m['symbol']==symbol)
            if int(payload['cik'])!=member['cik']:raise ValueError('Utility issuer mismatch')
            rows=[];documents=[]
            for report in member['reports']:
                if not report.get('saved'):continue
                data=(args.inputs/report['path']).read_bytes()
                extracted=extract_rows(data,member['cik'],report,asof);rows+=extracted
                documents.append({'url':report['url'],'path':report['path'],'sha256':hashlib.sha256(data).hexdigest(),
                                  'filed':report['filingDate'],'period':report['reportDate'],'own_issuer_dimensionless_rows':len(extracted)})
            normalized,added=merge_canonical(payload,rows)
            lineage.update(documents=documents,added_canonical_facts=added,
                           note='Only own-CIK dimensionless facts; original revenue-tag priority is preserved')
        financial=clean(mod.CompanyFacts(payload=normalized).snapshot(asof,2))
        repairs[symbol]={'financial':financial,'classification':classify(financial,asof,['USD']),
                         'evidence':lineage,'repair_scope':'CURRENT_RESEARCH_ONLY_NO_HISTORICAL_FILL_OR_FORMAL_ENTRY'}
    result={**previous,'phase':'09_CURRENT_UTILITY_REPAIRS','repairs':repairs,
            'historical_events_changed':False,'formal_admission_changed':False}
    (out/'current-financial-repairs-phase-09.json').write_text(json.dumps(clean(result),ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    print(json.dumps({s:{'period':repairs[s]['financial'].get('latest_period'),'status':repairs[s]['financial'].get('financial_status'),
                         'fields_and_age_ok':repairs[s]['classification']['fields_and_age_ok'],'missing':repairs[s]['classification']['missing']} for s in ('AEP','EXC','XEL')},indent=2))

if __name__=='__main__':main()
