"""Recreate the archived 89-stock inputs without permitting network requests.

This is input recovery, not the corrected historical QQQ strategy replay.
Materialize and safely extract the four Library inputs named in the summary.
"""
from pathlib import Path
import argparse
import runpy
import sys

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
    runpy.run_path(str(pit/'stage.py'),run_name='__main__')
    print('OFFLINE_REBUILD_COMPLETE',flush=True)
