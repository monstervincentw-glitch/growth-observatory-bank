"""Offline historical-universe preflight. Never substitutes missing securities.

The vendor reconstruction is an NDX candidate, not verified QQQ ETF holdings.
All source inputs remain immutable; this script writes only this research folder.
"""
from pathlib import Path
import hashlib
import json
import sys
import pandas as pd
import yaml

class TickerLoader(yaml.SafeLoader):
    pass

# YAML 1.1 interprets the valid ticker ON as True. Use a safe loader while
# preserving all scalar symbols and ISO dates as text.
TickerLoader.yaml_implicit_resolvers = {
    k: [(tag, pattern) for tag, pattern in values if tag not in (
        'tag:yaml.org,2002:bool', 'tag:yaml.org,2002:timestamp')]
    for k, values in yaml.SafeLoader.yaml_implicit_resolvers.items()
}

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
INPUTS = Path(sys.argv[1]).resolve()
OUT = ROOT / 'results'
OUT.mkdir(exist_ok=True)
END = '2026-12-23'

def write(name, obj):
    (OUT/name).write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False)+'\n')

manifest = json.loads((ROOT/'vendor-manifest.json').read_text())
for item in manifest['files']:
    p = ROOT/'vendor/n100tickers'/item['path']
    raw = p.read_bytes()
    # apply_patch can preserve an extra terminal empty line; normalize only if
    # the exact Git object hash proves the source's original bytes.
    candidates = [raw, raw.rstrip(b'\n')+b'\n', raw.rstrip(b'\n')]
    matched = next((b for b in candidates if hashlib.sha1(
        b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest() == item['sha']), None)
    if matched is None:
        raise ValueError('Source integrity mismatch: '+item['path'])
    if raw != matched:
        p.write_bytes(matched)
    item['sha256'] = hashlib.sha256(matched).hexdigest()
    item.pop('local', None)
write('source-manifest.json', manifest)

sources = ROOT/'vendor/n100tickers/src/nasdaq_100_ticker_history'
years = {y: yaml.load((sources/f'n100-ticker-changes-{y}.yaml').read_text(), Loader=TickerLoader)
         for y in range(2006, 2027)}
errors, changes, intervals, counts = [], [], [], []
previous = None
all_symbols = set()
for year, data in years.items():
    current = set(data['tickers_on_Jan_1'])
    if len(current) != len(data['tickers_on_Jan_1']):
        errors.append({'year': year, 'issue':'duplicate_anchor'})
    if previous is not None and previous != current:
        errors.append({'year':year, 'issue':'year_boundary_disagreement',
                       'lost':sorted(previous-current), 'added':sorted(current-previous)})
    start = f'{year}-01-01'
    for day, event in sorted((data.get('changes') or {}).items()):
        day = str(day)
        removed, added = set(event.get('difference', [])), set(event.get('union', []))
        if removed-current or added&current:
            errors.append({'date':day,'issue':'invalid_set_operation',
                           'missing_removed':sorted(removed-current),
                           'already_added':sorted(added&current)})
        intervals.append({'start':start,'end_exclusive':day,'symbols':sorted(current)})
        current = (current-removed)|added
        changes.append({'date':day,'added':sorted(added),'removed':sorted(removed)})
        start = day
    intervals.append({'start':start,'end_exclusive':f'{year+1}-01-01','symbols':sorted(current)})
    previous = current
    for interval in [i for i in intervals if i['start'].startswith(str(year))]:
        all_symbols.update(interval['symbols'])
        counts.append({'start':interval['start'],'end_exclusive':interval['end_exclusive'],
                       'equity_lines':len(interval['symbols'])})

official=json.loads((REPO/'docs/qqq-universe-correction-20261224/verified-index-events.json').read_text())
crosschecks=[]
for event in official:
    candidate = next((c for c in changes if c['date']==event['effectiveBeforeOpen']),None)
    passed = candidate is not None and all(set(candidate[k])==set(event[k]) for k in ('added','removed'))
    crosschecks.append({'date':event['effectiveBeforeOpen'],'passed':passed,
                        'official':{k:event[k] for k in ('added','removed','source')},
                        'candidate':candidate})
holdings=json.loads((REPO/'docs/qqq-holdings-20261222.json').read_text())
actual={h['ticker'] for h in holdings['holdings'] if h['securityTypeCode'] in ('COM','ADR','DRNY')}
current_diff={'date':holdings['effectiveBusinessDate'],'candidate_lines':len(previous),
              'qqq_equity_lines':len(actual),'candidate_only':sorted(previous-actual),
              'qqq_only':sorted(actual-previous)}
write('candidate-membership-intervals.json', {'status':'CANDIDATE_NDX_RECONSTRUCTION',
      'not_verified_qqq_holdings':True,'intervals':intervals})
write('candidate-change-events.json',changes)
write('official-crosschecks.json',crosschecks)
write('membership-validation.json', {'errors':errors,'current_qqq_comparison':current_diff,
      'official_event_checks_passed':sum(c['passed'] for c in crosschecks),
      'official_event_checks_total':len(crosschecks)})
pd.DataFrame(counts).to_csv(OUT/'membership-counts.csv',index=False)

# Reuse exact-symbol files; aliases or recycled tickers require security-lineage
# evidence and are deliberately not guessed here.
price_dates={};price_records=[];financial_records=[];financial_frames={}
for p in sorted(INPUTS.rglob('*_chart.json')):
    symbol=p.name.removesuffix('_chart.json')
    try:
        chart=json.loads(p.read_text())['chart']['result'][0]
        stamps=chart['timestamp']; quotes=chart['indicators']['quote'][0]
        valid=[t for i,t in enumerate(stamps) if quotes['close'][i] is not None and quotes['open'][i] is not None]
        dates=set(pd.to_datetime(valid,unit='s',utc=True).tz_convert('America/New_York').strftime('%Y-%m-%d'))
        price_dates.setdefault(symbol,set()).update(dates)
        price_records.append({'symbol':symbol,'path':str(p.relative_to(INPUTS)),
             'first':min(dates) if dates else None,'last':max(dates) if dates else None,
             'valid_open_close_sessions':len(dates)})
    except (ValueError,KeyError,TypeError,IndexError) as exc:
        price_records.append({'symbol':symbol,'path':str(p.relative_to(INPUTS)),'error':str(exc)})
for p in sorted(INPUTS.rglob('financial_events/*.csv')):
    symbol=p.stem
    df=pd.read_csv(p)
    if 'effective_date' not in df:continue
    fields=['revenue_growth','quarterly_growth','operating_margin','cfo_margin','shares','revenue_ttm',
            'max_input_filed','latest_period']
    good=df.financial_status.eq('ok') & df.reindex(columns=fields).notna().all(axis=1)
    accepted=df.loc[good].copy()
    # Availability follows the archived effective day and the latest input filing.
    if len(accepted):
        accepted=accepted[pd.to_datetime(accepted.max_input_filed).le(pd.to_datetime(accepted.effective_date))]
    if len(accepted):financial_frames.setdefault(symbol,[]).append(accepted)
    financial_records.append({'symbol':symbol,'path':str(p.relative_to(INPUTS)),
           'rows':len(df),'complete_rows':len(accepted),
           'first_complete':accepted.effective_date.min() if len(accepted) else None,
           'last_complete':accepted.effective_date.max() if len(accepted) else None})

sessions=sorted(s for s in price_dates.get('QQQ',set()) if '2006-01-01'<=s<=END)
cached_sessions=set(pd.read_csv(REPO/'performance/source/sessions.csv').iloc[:,0].astype(str))
sessions=sorted(set(sessions)|{s for s in cached_sessions if '2006-01-01'<=s<=END})
calendar=json.loads((OUT/'session-calendar.json').read_text())
sessions=calendar['sessions']
membership={};idx=0
for day in sessions:
    while idx+1<len(intervals) and intervals[idx]['end_exclusive']<=day:idx+=1
    assert intervals[idx]['start']<=day<intervals[idx]['end_exclusive']
    membership[day]=set(intervals[idx]['symbols'])

rows=[]
for symbol in sorted(all_symbols):
    member_days={d for d,ss in membership.items() if symbol in ss}
    quotes=price_dates.get(symbol,set())
    series=financial_frames.get(symbol,[])
    rows.append({'symbol':symbol,'member_first':min(member_days) if member_days else None,
        'member_last':max(member_days) if member_days else None,
        'member_sessions':len(member_days),'cached_price_sessions_in_membership':len(member_days&quotes),
        'missing_price_sessions_in_membership':len(member_days-quotes),
        'has_complete_financial_events':bool(series),
        'first_cached_financial_event':min(x.effective_date.min() for x in series) if series else None,
        'price_file_exists':symbol in price_dates,
        'security_lineage_status':'UNVERIFIED_EXACT_TICKER_ONLY'})
coverage=pd.DataFrame(rows)
coverage.to_csv(OUT/'symbol-input-coverage.csv',index=False)
coverage[~coverage.price_file_exists].to_csv(OUT/'missing-price-symbols.csv',index=False)
coverage[~coverage.has_complete_financial_events].to_csv(OUT/'missing-financial-symbols.csv',index=False)
pd.DataFrame(price_records).to_csv(OUT/'price-source-inventory.csv',index=False)
pd.DataFrame(financial_records).to_csv(OUT/'financial-source-inventory.csv',index=False)
daily=[{'date':d,'candidate_members':len(ss),
        'cached_prices':sum(d in price_dates.get(s,set()) for s in ss),
        'members_with_any_financial_event_file':sum(s in financial_frames for s in ss)} for d,ss in membership.items()]
pd.DataFrame(daily).to_csv(OUT/'daily-input-coverage.csv',index=False)
summary={'status':'BLOCKED_INPUT_GAPS','performance_emitted':False,
 'candidate_basis':'NDX reconstruction; QQQ ETF implementation dates unverified',
 'start':'2006-01-01','requested_through':END,'audited_sessions':len(sessions),
 'last_audited_session':sessions[-1], 'membership_intervals':len(intervals),'change_events':len(changes),
 'unique_historical_symbols':len(all_symbols),'membership_errors':errors,
 'official_event_checks_passed':sum(c['passed'] for c in crosschecks),
 'official_event_checks_total':len(crosschecks),'current_qqq_comparison':current_diff,
 'symbols_without_any_price_file':int((~coverage.price_file_exists).sum()),
 'symbols_without_complete_financial_events':int((~coverage.has_complete_financial_events).sum()),
 'member_sessions_missing_quotes':int(coverage.missing_price_sessions_in_membership.sum()),
 'total_member_sessions':int(coverage.member_sessions.sum()),
 'audit_external_requests':0, 'session_calendar':{k:v for k,v in calendar.items() if k!='sessions'},
 'blockers':['Exact historical QQQ holdings and implementation dates remain unverified',
             'Price and financial coverage gaps cannot be treated as disqualification',
             'Historical ticker-to-security lineage is not verified',
             'No current constituents may be backfilled into past membership'],
 'next_steps':['Resolve missing symbols by issuer/security ID, including delisted companies',
               'Acquire only missing input periods with a request ledger']}
write('preflight-run.json',summary)
ledger_path=OUT/'request-ledger.json'
if ledger_path.exists():
    summary['stage_public_data_requests']=json.loads(ledger_path.read_text())['market_data_api_requests']
rebuild_path=OUT/'offline-rebuild-summary.json'
if rebuild_path.exists():
    rebuilt=json.loads(rebuild_path.read_text())
    summary['offline_financial_rebuild']={k:rebuilt[k] for k in (
        'status','symbols','event_rows','complete_event_rows','validation_status','conflict_rows')}
    resolution_path=OUT/'early-rebuild-resolution-check.json'
    if resolution_path.exists():
        resolution=json.loads(resolution_path.read_text())
        summary['early_financial_conflict_resolution']=resolution
        if resolution.get('remaining_cross_check_conflicts',0):
            summary['blockers'].append('Archived financial extraction conflicts remain')
        summary['blockers'].append('Unstructured early filing extractions outside the 17 flagged rows need separate validation')
    elif rebuilt.get('conflict_rows',0):
        summary['blockers'].append('17 archived financial extraction versus official fact conflicts require review')
    summary['blockers'].append('Archived +2-day filing clock is not yet reconciled to current announcement-time three-report rules')
    write('preflight-run.json',summary)
print(json.dumps(summary,ensure_ascii=False,indent=2))
