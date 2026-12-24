"""Recreate the archived 89-stock inputs without permitting network requests.

This is input recovery, not the corrected historical QQQ strategy replay.
Materialize and safely extract the four Library inputs named in the summary.
"""
from pathlib import Path
import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import sys
import pandas as pd

parser=argparse.ArgumentParser()
parser.add_argument('inputs',type=Path)
args=parser.parse_args()
inputs=args.inputs.resolve()
pit=inputs/'US_Primary_PIT_Study_2006_2026'
original=inputs/'Growth_Backtest_2016_2026_Reproducible/growth_backtest_2016_2026'
if not (original/'us/config.json').is_file() or not (pit/'stage.py').is_file():
    raise SystemExit('Restore the original Library archives before rebuilding')
source=pit/'source'
source.mkdir(exist_ok=True)
binding=source/'growth_backtest_2016_2026'
if binding.exists() and binding.resolve()!=original:
    raise SystemExit('Existing source binding points to another archive')
if not binding.exists():binding.symlink_to(original,target_is_directory=True)

def offline(event,args):
    if event=='socket.connect':
        raise RuntimeError('Offline recovery forbids network access')

if __name__=='__main__':
    sys.path.insert(0,str(pit))
    sys.addaudithook(offline)
    print('Offline input recovery started',flush=True)
    import stage
    event_dir=stage.BASE/'data/processed/financial_events'
    before={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in event_dir.glob('*.csv')}
    symbols=stage.init()
    sys.path.insert(0,str(stage.BASE))
    cfg=dict(json.loads((stage.BASE/'config.json').read_text()),start=stage.FIRST,end=stage.EDGE)
    manifest=pd.read_csv(stage.ARCH/'filing_manifest.csv')
    research=Path(__file__).resolve().parent
    corrected=research/'results/parsed-filings-corrected.csv'
    resolution_path=research/'results/early-financial-resolution.json'
    if not resolution_path.exists() or not corrected.exists():
        raise SystemExit('Run resolve_early_conflicts.py before the corrected recovery')
    resolution=json.loads(resolution_path.read_text())
    assert resolution['status']=='RESOLVED' and resolution['resolved_rows']==resolution['flagged_rows']==17
    assert hashlib.sha256((pit/'parsed_filings.csv').read_bytes()).hexdigest()==resolution['original_parsed_sha256']
    assert hashlib.sha256(corrected.read_bytes()).hexdigest()==resolution['corrected_parsed_sha256']
    parsed=pd.read_csv(corrected)
    metrics=['revenue','operating_income','cfo','shares','shares_date','revenue_ytd','operating_ytd']
    parsed=parsed.reindex(columns=list(dict.fromkeys([*parsed.columns,*metrics])))
    jobs=[(s,manifest[manifest.symbol.eq(s)],parsed[parsed.symbol.eq(s)],cfg) for s in symbols]
    rows=[]
    with ProcessPoolExecutor(max_workers=4) as pool:
        for number,items in enumerate(pool.map(stage.prep_symbol,jobs),1):
            rows.extend(items)
            if number%15==0 or number==len(symbols):print('Rebuilt',number,'/',len(symbols),flush=True)
    audit=pd.DataFrame(rows)
    audit.to_csv(research/'results/early-rebuild-audit-corrected.csv',index=False)
    conflicts=int(audit.cross_check_mismatch.fillna('').ne('').sum())
    after={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in event_dir.glob('*.csv')}
    result={'status':'PASS' if conflicts==0 else 'CONFLICTS_REMAIN','symbols':len(symbols),
        'remaining_cross_check_conflicts':conflicts,'event_files_byte_identical':before==after,
        'changed_event_files':[name for name in sorted(set(before)|set(after)) if before.get(name)!=after.get(name)],
        'network_requests':0,'original_parsed_preserved':True,
        'explanation':'Conflicting parser values were already ignored where the same original official fact existed.'}
    (research/'results/early-rebuild-resolution-check.json').write_text(json.dumps(result,indent=2)+'\n')
    if conflicts:raise RuntimeError('Unresolved cross-check conflict')
    print(json.dumps(result),flush=True)
    print('OFFLINE_REBUILD_COMPLETE',flush=True)
