"""Convert newly cached SEC facts to candidate event rows without network access.

Uses the original extractor and +2-day filing clock for input coverage only.
Announcement-time three-report strategy validation is a separate required gate.
"""
from pathlib import Path
import argparse
import importlib.util
import hashlib
import json
import sys
import pandas as pd

ROOT=Path(__file__).resolve().parent
parser=argparse.ArgumentParser()
parser.add_argument('inputs',type=Path)
args=parser.parse_args()
inputs=args.inputs.resolve()
source=inputs/'Growth_Backtest_2016_2026_Reproducible/growth_backtest_2016_2026/us/fundamentals.py'
spec=importlib.util.spec_from_file_location('archived_fundamentals',source)
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
calendar=json.loads((ROOT/'results/session-calendar.json').read_text())['sessions']
cal=pd.DatetimeIndex(pd.to_datetime(['2005-12-30',*calendar]))
out=inputs/'public-missing-prices/data/processed/financial_events'
out.mkdir(parents=True,exist_ok=True)

def offline(event,args):
    if event=='socket.connect':raise RuntimeError('Candidate financial build forbids network access')

sys.addaudithook(offline)
records=[]
for path in sorted((inputs/'public-missing-prices').glob('*_facts.json')):
    symbol=path.name.removesuffix('_facts.json')
    facts=module.CompanyFacts(path)
    dates={cal[0]}
    for frame in facts.metrics.values():
        if frame.empty:continue
        for filed in frame.filed.unique():
            ready=pd.Timestamp(filed)+pd.Timedelta(days=2)
            if ready<=cal[0] or ready>cal[-1]:continue
            dates.add(cal[cal.searchsorted(ready)])
    rows=[]
    for date in sorted(dates):
        row=facts.snapshot(date,2)
        row.update(symbol=symbol,effective_date=date)
        rows.append(row)
    df=pd.DataFrame(rows)
    good=df.financial_status.eq('ok')
    target=out/f'{symbol}.csv';df.to_csv(target,index=False)
    records.append({'symbol':symbol,'events':len(df),'financial_status_ok_events':int(good.sum()),
        'first_ok':str(df.loc[good,'effective_date'].min().date()) if good.any() else None,
        'cik':facts.cik,'company':facts.name,'source_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
        'extractor_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
        'candidate_event_sha256':hashlib.sha256(target.read_bytes()).hexdigest(),
        'status':'CANDIDATE_NOT_STRATEGY_APPROVED','filing_lag_days':2})
    print(symbol,len(df),'events',flush=True)
(ROOT/'results/new-financial-events-summary.json').write_text(json.dumps(records,ensure_ascii=False,indent=2)+'\n')
