"""Resolve flagged parser conflicts using the same filing's exact SEC fact range.

Never uses a later filing to repair an earlier decision's financial information.
Writes a corrected derivative, preserving the original parsed archive unchanged.
"""
from pathlib import Path
import argparse
import hashlib
import importlib.util
import json
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parent
parser=argparse.ArgumentParser();parser.add_argument('inputs',type=Path)
inputs=parser.parse_args().inputs.resolve()
pit=inputs/'US_Primary_PIT_Study_2006_2026'
original=inputs/'Growth_Backtest_2016_2026_Reproducible/growth_backtest_2016_2026/us'
spec=importlib.util.spec_from_file_location('archive_facts',original/'fundamentals.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
parsed=pd.read_csv(pit/'parsed_filings.csv')
manifest=pd.read_csv(pit/'inputs/filing_manifest.csv')
conflicts=pd.read_csv(ROOT/'results/early-financial-conflicts.csv')
corrected=parsed.copy();evidence=[]
for conflict in conflicts.itertuples():
    selected=parsed[(parsed.symbol==conflict.symbol)&(parsed.accession==conflict.accession)&(parsed.period==conflict.period)]
    if len(selected)!=1:raise ValueError('Ambiguous original filing row')
    idx=selected.index[0];row=selected.iloc[0]
    docs=manifest[manifest.symbol.eq(row.symbol)]
    ds=docs[~docs.form.str.endswith('/A')].sort_values('period').drop_duplicates('period')
    known=ds[ds.period.lt(row.period)&ds.filing_date.le(row.filing_date)]
    annual=ds[ds.form.eq('10-K')&ds.period.lt(row.period)&ds.filing_date.le(row.filing_date)]
    if known.empty or annual.empty:raise ValueError('Cannot establish fiscal period')
    quarter_start=str((pd.Timestamp(known.period.iloc[-1])+pd.Timedelta(days=1)).date())
    fiscal_start=str((pd.Timestamp(annual.period.iloc[-1])+pd.Timedelta(days=1)).date())
    annual_report=row.form.startswith('10-K')
    raw_path=original/f'data/raw/{row.symbol}_facts.json'
    staged_path=pit/f'engine_verified/data/raw/{row.symbol}_facts.json'
    raw=json.loads(raw_path.read_text());staged=json.loads(staged_path.read_text())
    fields=[('revenue','revenue',fiscal_start if annual_report else quarter_start),
            ('operating_income','operating_income',fiscal_start if annual_report else quarter_start),
            ('cfo','cfo',fiscal_start)]
    if not annual_report and quarter_start!=fiscal_start:
        fields += [('revenue_ytd','revenue',fiscal_start),('operating_ytd','operating_income',fiscal_start)]
    changes=[]
    for column,kind,start in fields:
        if pd.isna(row[column]):continue
        allfacts=[dict(tag=tag,taxonomy=taxonomy,**q)
            for taxonomy,tags in raw['facts'].items() for tag in module.TAGS[kind]
            for q in tags.get(tag,{}).get('units',{}).get('USD',[])
            if q.get('accn')==row.accession and q.get('filed')==row.filing_date]
        exact=[q for q in allfacts if q.get('start')==start and q.get('end')==row.period]
        values={q['val'] for q in exact}
        if len(values)!=1:raise ValueError(f'No unique original official fact: {row.symbol} {column}')
        value=next(iter(values));old=float(row[column])
        if np.isclose(old,value,rtol=.003,atol=1):continue
        retained=[q for tags in staged['facts'].values() for tag in module.TAGS[kind]
            for q in tags.get(tag,{}).get('units',{}).get('USD',[])
            if q.get('accn')==row.accession and q.get('end')==row.period
            and q.get('start')==start and not q.get('legacy_html')]
        if not any(np.isclose(q['val'],value,rtol=1e-12,atol=0) for q in retained):
            raise ValueError('Official fact missing in reconstructed input')
        alternate=[{k:q.get(k) for k in ('start','end','val')} for q in allfacts
                   if np.isclose(q['val'],old,rtol=.003,atol=1)]
        reason=('UNIT_SCALE_1000' if np.isclose(old*1000,value,rtol=.003,atol=1)
                else 'TRAILING_TWELVE_MONTHS_INSTEAD_OF_FISCAL_YTD' if any(
                    q['end']==row.period and q['start']!=start for q in alternate)
                else 'COMPARATIVE_PERIOD_COLUMN' if alternate else 'PARSED_VALUE_MISMATCH')
        corrected.at[idx,column]=value
        changes.append({'column':column,'original_parsed_value':old,'corrected_value':value,
                        'start':start,'end':row.period,'filed':row.filing_date,
                        'tag':exact[0]['tag'],'reason':reason,'alternate_range_matches':alternate,
                        'official_fact_already_retained_in_rebuilt_input':True})
    evidence.append({'symbol':row.symbol,'accession':row.accession,'period':row.period,
        'source':manifest[manifest.accession.eq(row.accession)].url.iloc[0],
        'source_facts_sha256':hashlib.sha256(raw_path.read_bytes()).hexdigest(),
        'status':'RESOLVED_BY_SAME_FILING_OFFICIAL_FACTS','changes':changes})
destination=ROOT/'results/parsed-filings-corrected.csv'
corrected.to_csv(destination,index=False)
result={'status':'RESOLVED','flagged_rows':len(conflicts),'resolved_rows':len(evidence),
        'corrected_fields':sum(len(x['changes']) for x in evidence),'external_requests':0,
        'original_parsed_sha256':hashlib.sha256((pit/'parsed_filings.csv').read_bytes()).hexdigest(),
        'corrected_parsed_sha256':hashlib.sha256(destination.read_bytes()).hexdigest(),
        'no_future_filing_used':True,'reconstructed_inputs_retained_official_values':True,
        'scope':'17 flagged conflicts only; older unstructured financial extractions still need separate validation',
        'rows':evidence}
(ROOT/'results/early-financial-resolution.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
print({k:v for k,v in result.items() if k!='rows'})
