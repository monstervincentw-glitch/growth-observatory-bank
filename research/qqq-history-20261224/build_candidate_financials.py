"""Build cached candidate SEC events offline, reusing unchanged prior outputs.

The archived +2-day filing clock is input research, not announcement-time approval.
"""
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
import argparse
import importlib.util
import hashlib
import json
import sys
import pandas as pd

ROOT=Path(__file__).resolve().parent
SCHEMA=2

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def offline(event,args):
    if event=='socket.connect':raise RuntimeError('Candidate financial build forbids network access')

def initialize(source,calendar):
    global facts_module,cal
    spec=importlib.util.spec_from_file_location('archived_fundamentals',source)
    facts_module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(facts_module)
    cal=pd.DatetimeIndex(pd.to_datetime(['2005-12-30',*calendar]))
    sys.addaudithook(offline)

def build(job):
    path,target,source_hash,calendar_hash,window=job
    symbol=path.name.removesuffix('_facts.json')
    facts=facts_module.CompanyFacts(path)
    dates={cal[0]}
    for frame in facts.metrics.values():
        if frame.empty:continue
        for filed in frame.filed.unique():
            ready=pd.Timestamp(filed)+pd.Timedelta(days=2)
            if ready<=cal[0] or ready>cal[-1]:continue
            dates.add(cal[cal.searchsorted(ready)])
    rows=[]
    if window:
        cutoff=pd.Timestamp(window['acquire_from'])
        dates={d for d in dates if d>=cutoff}
        dates.add(cal[cal.searchsorted(cutoff)])
    for date in sorted(dates):
        row=facts.snapshot(date,2)
        row.update(symbol=symbol,effective_date=date)
        rows.append(row)
    df=pd.DataFrame(rows);good=df.financial_status.eq('ok')
    temporary=target.with_suffix('.tmp');df.to_csv(temporary,index=False);temporary.replace(target)
    return {'symbol':symbol,'events':len(df),'financial_status_ok_events':int(good.sum()),
        'first_ok':str(df.loc[good,'effective_date'].min().date()) if good.any() else None,
        'cik':facts.cik,'company':facts.name,'source_sha256':sha(path),
        'extractor_sha256':source_hash,'calendar_sha256':calendar_hash,
        'candidate_event_sha256':sha(target),'build_schema':SCHEMA,
        'status':'CANDIDATE_NOT_STRATEGY_APPROVED','filing_lag_days':2,
        'security_window':window}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('inputs',type=Path)
    args=parser.parse_args();inputs=args.inputs.resolve()
    source=inputs/'Growth_Backtest_2016_2026_Reproducible/growth_backtest_2016_2026/us/fundamentals.py'
    calendar_path=ROOT/'results/session-calendar.json'
    calendar=json.loads(calendar_path.read_text())['sessions']
    source_hash,calendar_hash=sha(source),sha(calendar_path)
    out=inputs/'public-missing-prices/data/processed/financial_events';out.mkdir(parents=True,exist_ok=True)
    summary=ROOT/'results/new-financial-events-summary.json'
    old={r['symbol']:r for r in json.loads(summary.read_text())} if summary.exists() else {}
    windows={s['symbol']:{'acquire_from':s['acquire_from'],
                         'facts_cik':s['facts_cik'],
                         'scope':'CURRENT_SECURITY_ONLY_NOT_FULL_HISTORY'}
             for s in json.loads((ROOT/'current-security-acquisition.json').read_text())['securities']}
    records=[];jobs=[]
    for path in sorted((inputs/'public-missing-prices').glob('*_facts.json')):
        symbol=path.name.removesuffix('_facts.json');target=out/f'{symbol}.csv';prior=old.get(symbol,{})
        window=windows.get(symbol)
        if window and int(json.loads(path.read_text()).get('cik',-1))!=window['facts_cik']:
            raise ValueError('Reviewed security facts CIK mismatch: '+symbol)
        if (target.exists() and prior.get('source_sha256')==sha(path)
            and prior.get('extractor_sha256')==source_hash and prior.get('calendar_sha256')==calendar_hash
            and prior.get('candidate_event_sha256')==sha(target) and prior.get('build_schema')==SCHEMA
            and prior.get('security_window')==window):
            records.append(prior);continue
        jobs.append((path,target,source_hash,calendar_hash,window))
    reused=len(records)
    def save():
        temporary=summary.with_suffix('.tmp')
        temporary.write_text(json.dumps(sorted(records,key=lambda r:r['symbol']),ensure_ascii=False,indent=2)+'\n')
        temporary.replace(summary)
    with ProcessPoolExecutor(max_workers=4,initializer=initialize,initargs=(source,calendar)) as pool:
        for record in pool.map(build,jobs):
            records.append(record);save()
            print(record['symbol'],record['events'],'events',flush=True)
    save()
    print('Rebuilt',len(jobs),'reused',reused,'total',len(records),flush=True)

if __name__=='__main__':main()
