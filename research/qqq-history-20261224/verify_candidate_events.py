"""Reproducible, network-free candidate event timing / identity checks."""
from pathlib import Path
import argparse
import hashlib
import json
import pandas as pd

ROOT=Path(__file__).resolve().parent
FIELDS=['revenue_growth','quarterly_growth','operating_margin','cfo_margin','shares',
        'revenue_ttm','max_input_filed','latest_period']

def main():
    parser=argparse.ArgumentParser();parser.add_argument('inputs',type=Path)
    args=parser.parse_args();out=ROOT/'results'
    records=json.loads((out/'new-financial-events-summary.json').read_text())
    windows={s['symbol']:s for s in json.loads((ROOT/'current-security-acquisition.json').read_text())['securities']}
    checks=[];gaps=[]
    for record in records:
        symbol=record['symbol']
        path=args.inputs/'public-missing-prices/data/processed/financial_events'/f'{symbol}.csv'
        assert hashlib.sha256(path.read_bytes()).hexdigest()==record['candidate_event_sha256'],symbol
        df=pd.read_csv(path);effective=pd.to_datetime(df.effective_date)
        assert effective.is_monotonic_increasing and effective.is_unique,symbol
        assert effective.max()<=pd.Timestamp('2026-12-23'),symbol
        dated=df.max_input_filed.notna() if 'max_input_filed' in df else pd.Series(False,index=df.index)
        if dated.any():
            assert (effective[dated]>=pd.to_datetime(df.loc[dated,'max_input_filed'])+pd.Timedelta(days=2)).all(),symbol
            assert (pd.to_datetime(df.loc[dated,'latest_period'])<=effective[dated]).all(),symbol
        if symbol in windows:
            assert effective.min()>=pd.Timestamp(windows[symbol]['acquire_from']),symbol
            assert df.cik.astype(int).eq(windows[symbol]['facts_cik']).all(),symbol
        values=df.reindex(columns=FIELDS)
        missing=[field for field in FIELDS if values[field].isna().all()]
        complete=df.financial_status.eq('ok')&values.notna().all(axis=1)
        if missing:
            gaps.append({'symbol':symbol,'company':record['company'],'cik':record['cik'],
                         'missing_across_all_events':';'.join(missing),'event_rows':len(df)})
        checks.append({'symbol':symbol,'event_rows':len(df),'dated_rows':int(dated.sum()),
                       'complete_rows':int(complete.sum()),'filing_clock_checked':bool(dated.any()),
                       'current_security_window_checked':symbol in windows,
                       'sha256':record['candidate_event_sha256']})
    pd.DataFrame(gaps,columns=['symbol','company','cik','missing_across_all_events','event_rows']).to_csv(
        out/'new-financial-field-gaps.csv',index=False)
    summary={'status':'PASS','files':len(checks),'event_rows':sum(r['event_rows'] for r in checks),
             'complete_event_rows':sum(r['complete_rows'] for r in checks),
             'files_with_fields_missing_across_all_events':len(gaps),
             'not_announcement_clock_or_strategy_approval':True,'external_requests':0,'checks':checks}
    (out/'new-financial-availability-checks-phase-03.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(json.dumps({k:v for k,v in summary.items() if k!='checks'},indent=2))

if __name__=='__main__':main()
