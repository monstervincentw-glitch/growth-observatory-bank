"""Export the same complete current-QQQ table shown on the bank website."""
import argparse
import collections
import csv
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shared.validation import validate
from shared.pool_membership import pool_rows
from shared.candidates import candidate_status

def export(source, destination):
    snapshot=json.loads(Path(source).read_text())
    validate(snapshot)
    block=snapshot['markets']['US'];pool=block['macro']['researchPool']
    rows=pool_rows(block,signal_available=True)
    selected=set(pool['latestQQQSymbols'])
    assert len(rows)==len(selected) and {r['代號'] for r in rows}==selected
    assert len(selected)==101, 'Review the official roster change before export'
    observed=[s for s in block['stocks'] if s['symbol'] in selected]
    assert not any(s.get('researchRank') for s in block['stocks'] if s['symbol'] not in selected)
    with Path(destination).open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    counts=collections.Counter(candidate_status(s,block['macro'],True)['entry_label'] for s in observed)
    report={'marketAsOf':block['macro']['marketAsOf'],'rosterAsOf':pool['sourceAsOf'],
            'rosterSHA256':pool['sourceHash'],'generatedAt':snapshot['generatedAt'],
            'qqqLines':len(rows),'observed':len(observed),'pending':len(selected)-len(observed),
            'results':dict(counts),'outsideTracked':len(block['stocks'])-len(observed),
            'pendingReasons':{m['symbol']:m.get('reasons',[]) for m in pool['members'] if m['symbol'] not in {s['symbol'] for s in observed}},
            'historicalBacktestComplete':False,'csv':Path(destination).name}
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return report

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('source');parser.add_argument('destination');args=parser.parse_args()
    export(args.source,args.destination)
