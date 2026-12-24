"""Resume bounded batches with a phase-wide request ceiling and disk checkpoints."""
from pathlib import Path
import argparse
import json
import subprocess
import sys

ROOT=Path(__file__).resolve().parent
parser=argparse.ArgumentParser()
parser.add_argument('inputs',type=Path)
parser.add_argument('--max-requests',type=int,default=112)
parser.add_argument('--max-batches',type=int,default=8)
args=parser.parse_args()
if not 1<=args.max_requests<=112 or not 1<=args.max_batches<=8:
    raise SystemExit('Phase exceeds the research request ceiling')
ledger=ROOT/'results/request-ledger.json'
def read():return json.loads(ledger.read_text())
initial=read()
start=sum(initial['market_data_api_requests'].values())
phase={'status':'RUNNING','max_requests':args.max_requests,'max_batches':args.max_batches,
       'starting_total_requests':start,'completed_batches':0}
output=ROOT/'results/acquisition-phase-02.json'
def save():output.write_text(json.dumps(phase,ensure_ascii=False,indent=2)+'\n')
save()
for number in range(args.max_batches):
    used=sum(read()['market_data_api_requests'].values())-start
    remaining=args.max_requests-used
    if remaining<2:
        phase['stop_reason']='PHASE_REQUEST_BUDGET';break
    limit=min(8,remaining//2)
    log=ROOT/f'results/acquisition-phase-02-batch-{number+1:02}.log'
    with log.open('w') as stream:
        result=subprocess.run([sys.executable,str(ROOT/'acquire_missing_batch.py'),
            str(args.inputs.resolve()),'--limit',str(limit),'--max-requests',str(min(17,remaining))],
            stdout=stream,stderr=subprocess.STDOUT)
    latest=read()['acquisition_batches'][-1]
    phase['completed_batches']+=1
    phase['used_requests']=sum(read()['market_data_api_requests'].values())-start
    phase['last_symbols']=latest.get('symbols',[])
    save()
    print('Batch',number+1,latest.get('status'),'symbols',latest.get('symbols'),
          'phase requests',phase['used_requests'],flush=True)
    if result.returncode:
        phase['stop_reason']='BATCH_ERROR';phase['status']='STOPPED';break
    if latest.get('blocked_providers'):
        phase['stop_reason']='PROVIDER_ACCESS_OR_RATE_LIMIT';break
    if not latest.get('symbols'):
        phase['stop_reason']='NO_UNAMBIGUOUS_CURRENT_ISSUER_GAPS';break
else:phase['stop_reason']='MAX_BATCHES'
phase['status']='COMPLETE' if phase['status']=='RUNNING' else phase['status']
phase['used_requests']=sum(read()['market_data_api_requests'].values())-start
save()
print(json.dumps(phase,ensure_ascii=False),flush=True)
