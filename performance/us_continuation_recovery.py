"""Bounded current US continuation only; preserve all Taiwan outputs bytewise."""
import argparse,hashlib,json,os,subprocess
from datetime import datetime,timezone
from pathlib import Path
from research_inputs import research_release
from continuation_sync import build_market
from production import primary,save
from primary_valuation import mark_valuation
from three_report_continue import run as continue_three_reports
ROOT=Path(__file__).resolve().parents[1]

def taiwan_files(root):
    return {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file() and '.git' not in p.parts and
            ('TW' in p.relative_to(root).parts or p.name.startswith('TW-'))}

def main():
    p=argparse.ArgumentParser();p.add_argument('inputs',type=Path);p.add_argument('output',type=Path);p.add_argument('--run',required=True)
    a=p.parse_args();a.inputs=a.inputs.resolve();a.output=a.output.resolve()
    request=json.loads((ROOT/'data/us-continuation-recovery-request.json').read_bytes())
    if request['market']!='US' or request['max_phases']!=12 or request['requests_per_phase']!=8:raise ValueError('Unexpected recovery scope or request limit')
    entry=research_release(a.inputs/'release.json');day=entry['snapshot']['markets']['US']['macro']['marketAsOf']
    entry['attempts']=json.loads((a.inputs/'attempts.json').read_bytes())
    if day!=request['as_of_close']:raise ValueError('Published US close differs from the reviewed recovery close')
    before_inputs=taiwan_files(a.inputs);before_outputs=taiwan_files(a.output)
    old_status=json.loads((a.output/'status.json').read_bytes());old_tw=old_status['results'].get('TW')
    # Use the validated pinned publication; do not refresh financial statements,
    # macro releases, QQQ membership, or the shared Sheets batch.
    folder=a.inputs/'us-continuation-recovery';folder.mkdir(exist_ok=True)
    save(folder/'tw-guard.json',{'inputs':before_inputs,'outputs':before_outputs})
    snapshot=folder/'snapshot.json';save(snapshot,entry['snapshot'])
    report={'schema':1,'run':a.run,'scope':'US','through':day,'source_batch':entry['batch'],'TW_changed':False,'phases':[]}
    try:
        for phase in range(1,request['max_phases']+1):
            env={**os.environ,'US_RECOVERY_PHASE':str(phase)}
            subprocess.run(['node',str(ROOT/'engine/run-us-continuation-recovery.mjs'),str(snapshot),str(a.inputs),
                            str(a.inputs/'continuation-runtime.json.gz'),'["US"]'],cwd=ROOT,env=env,check=True,timeout=600)
            quotes=json.loads((a.inputs/'continuation-quotes.json').read_bytes())
            errors=quotes.get('errors',{})
            report['phases'].append({'phase':phase,'errors':errors})
            save(folder/'result.json',report)
            if not errors:break
            if 'US_RECOVERY_BATCH_BUDGET' not in errors.get('US',''):raise ValueError('US price recovery stopped: '+str(errors))
        else:raise ValueError('US price recovery reached the reviewed phase limit')
        build_market(a.inputs,a.output,entry,quotes,'US',datetime.now(timezone.utc).isoformat(),entry['batch'])
        result=primary(a.inputs,entry,a.output,'US')
        result['valuationThrough']=mark_valuation(a.inputs,entry,a.output,'US')
        three=continue_three_reports(a.inputs,a.output)
        ready=(result.get('status') in ('VERIFIED','NO_NEW_DATA') and result.get('through')==day and
               three.get('status') in ('VERIFIED','NO_NEW_DATA') and three.get('through')==day)
        report.update(status='COMPLETE' if ready else 'PARTIAL',US=result,three_report=three)
        status={**old_status,'run':a.run,'at':datetime.now(timezone.utc).isoformat(),'results':{**old_status['results'],'US':result}}
        assert status['results'].get('TW')==old_tw
        save(a.output/'status.json',status);save(a.output/'runs'/f'{a.run}.json',status)
    except Exception as exc:
        report.update(status='STOPPED_WITH_CHECKPOINT',error=str(exc)[:1000]);raise
    finally:
        assert taiwan_files(a.inputs)==before_inputs,'Taiwan source files changed during US recovery'
        assert taiwan_files(a.output)==before_outputs,'Taiwan performance files changed during US recovery'
        ledger=folder/'request-log.json'
        if ledger.exists():
            data=json.loads(ledger.read_bytes());report.update(source_requests=len(data['requests']),cache_hits=sum(x['cacheHits'] for x in data['phases']))
        save(folder/'result.json',report)
        print(json.dumps(report,ensure_ascii=False,indent=2))
    if report['status']!='COMPLETE':raise ValueError('US source data saved; performance continuity still needs attention')
if __name__=='__main__':main()
