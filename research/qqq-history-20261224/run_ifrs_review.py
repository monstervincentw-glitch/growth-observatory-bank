"""Review the saved TRI facts only; emit isolated evidence, never live events."""
from pathlib import Path
from datetime import date,timedelta
import argparse,csv,hashlib,json,sys
from ifrs_adapter import extract_rows,quarters,snapshot

ROOT=Path(__file__).resolve().parent

def offline(event,args):
    if event=='socket.connect':raise RuntimeError('IFRS review forbids network access')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('inputs',type=Path)
    args=parser.parse_args();sys.addaudithook(offline)
    source=args.inputs/'public-missing-prices/TRI_facts.json'
    raw=source.read_bytes();payload=json.loads(raw)
    assert int(payload['cik'])==1075124
    rows,rejected=extract_rows(payload)
    out=ROOT/'results/ifrs-review';out.mkdir(exist_ok=True)
    with (out/'TRI_normalized_facts.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=['metric','taxonomy','tag','priority','unit','start','end','filed','value','accn','form'])
        writer.writeheader();writer.writerows(rows)
    calendar=json.loads((ROOT/'results/session-calendar.json').read_text())['sessions']
    dates={calendar[0]}
    for row in rows:
        ready=(date.fromisoformat(row['filed'])+timedelta(days=2)).isoformat()
        if ready<=calendar[-1]:
            dates.add(next((d for d in calendar if d>=ready),calendar[-1]))
    events=[snapshot(payload,d,'USD') for d in sorted(dates)]
    fields=sorted({k for event in events for k in event})
    with (out/'TRI_candidate_snapshots.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader();writer.writerows(events)
    latest=snapshot(payload,calendar[-1],'USD')
    evidence={metric:quarters(rows,metric,calendar[-1],'USD') for metric in ('revenue','operating_income','cfo')}
    for metric,values in evidence.items():
        for quarter in values:
            assert quarter['unit']=='USD'
            assert quarter['filed']<=(date.fromisoformat(calendar[-1])-timedelta(days=2)).isoformat()
            assert quarter['end']<=calendar[-1]
            if quarter['derived']:assert len({r['accn'] for r in quarter['evidence']})==1
    report={'status':'PARSER_REPAIRED_DATA_GAPS_RETAINED','symbol':'TRI','as_of':calendar[-1],
            'source_path':source.relative_to(args.inputs).as_posix(),
            'source_sha256':hashlib.sha256(raw).hexdigest(),
            'adapter_sha256':hashlib.sha256((ROOT/'ifrs_adapter.py').read_bytes()).hexdigest(),
            'normalized_source_rows':len(rows),'rejected_rows':rejected,
            'candidate_snapshots':len(events),'latest_snapshot':latest,
            'quarter_evidence':evidence,'provider_requests':0,
            'production_changed':False,'historical_event_inventory_changed':False,
            'notes':['Missing Q3/Q4 intervals remain missing; annual minus half-year is not a quarter',
                     'Quarter derivations require same accession, currency and exact nested intervals',
                     'Saved standard share facts are too old; no EPS weighted-average substitution',
                     'Archived filing+2-day clock is not announcement-time verification']}
    (out/'TRI_review.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    print(json.dumps({k:v for k,v in report.items() if k not in ('quarter_evidence','rejected_rows')},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
