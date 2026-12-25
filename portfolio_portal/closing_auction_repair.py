"""One bounded recovery for daily closes omitted by Yahoo on 2026-12-24."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import tempfile

KEY = 'closingAuctionRepair20261225'
DAY = '2026-12-24'


def candidates(snapshot):
    block = snapshot['markets']['US']
    if block['macro']['marketAsOf'] != DAY:
        return []
    pool = block['macro'].get('researchPool') or {}
    if pool.get('selectionPolicy') != 'qqq-current-v1':
        return []
    observed = {s['symbol'] for s in block['stocks']}
    return [m for m in pool.get('members', [])
            if m['symbol'] in pool.get('latestQQQSymbols', [])
            and m['symbol'] not in observed and (not m.get(KEY) or
                (m[KEY].get('at') == '2026-12-25T01:15:06.187665+00:00'
                 and m.get('inspectedAt', '') < '2026-12-25T01:15:06'))
            and m.get('lastAttemptDay') == DAY
            and isinstance(m.get('eligibleAfter'), str) and m['eligibleAfter'] <= DAY
            and any('最新完整行情 2026-12-23，目標 2026-12-24 尚待補齊' in r
                    for r in m.get('reasons', []))]


def run(book, node=None):
    from research import decode_envelope
    from pool_check import envelope
    from pipeline_worker import ROOT, ensure_node, write_rows
    for group in range(5):
        entry = decode_envelope(book.values_get('bank_snapshot!A1:E300').get('values', []))
        work = candidates(entry['snapshot'])[:8]
        if not work:
            return
        selected = [m['symbol'] for m in work]
        at = datetime.now(timezone.utc).isoformat()
        for member in work:
            previous=member.get(KEY)
            member[KEY] = {'at': at, 'maximumAdditionalAttempts': 1,
                           'deferredReservation': previous,
                           'savedBenchmark': 'qqq-reference-20261224.json',
                           'reason': 'Verified closing-auction recovery now available'}
        checkpoint = envelope(entry['snapshot'])
        if len(checkpoint) > 300:
            raise ValueError('Recovery checkpoint exceeds sheet bounds')
        write_rows(book, 'bank_snapshot!A1:E300', checkpoint + [[''] * 5] * (300-len(checkpoint)))
        reserved = decode_envelope(checkpoint)
        try:
            node = node or ensure_node()
            with tempfile.TemporaryDirectory() as folder:
                source, target = Path(folder)/'input.json', Path(folder)/'output.json'
                source.write_text(json.dumps({'snapshot': entry['snapshot'], 'reservedSymbols': selected}))
                subprocess.run([node, '--max-old-space-size=192', str(ROOT/'engine/pool-job.mjs'),
                                str(source), str(target)], cwd=ROOT, check=True, timeout=600)
                outcome = json.loads(target.read_text())
            if outcome.get('unchanged'):
                print(json.dumps({'qqq_close_repair_deferred': outcome.get('reason', 'NO_WORK'), 'error': outcome.get('error')}), flush=True)
                return
            incoming = decode_envelope(outcome['rows'])
            if len(outcome['rows']) > 300 or incoming['snapshot']['markets']['TW'] != entry['snapshot']['markets']['TW']:
                raise ValueError('Recovery changed another market or exceeded bounds')
            latest = decode_envelope(book.values_get('bank_snapshot!A1:E300').get('values', []))
            if latest['checksum'] != reserved['checksum']:
                raise RuntimeError('A newer snapshot was published; recovery not overwritten')
            rows = outcome['rows']
            write_rows(book, 'bank_snapshot!A1:E300', rows + [[''] * 5] * (300-len(rows)))
            saved = decode_envelope(book.values_get('bank_snapshot!A1:E300').get('values', []))
            if saved['checksum'] != incoming['checksum']:
                raise RuntimeError('Recovery publication could not be verified')
            pool = incoming['snapshot']['markets']['US']['macro']['researchPool']
            print(json.dumps({'qqq_close_repair': {'group': group+1, 'symbols': selected,
                  'collected': outcome['collected'], 'pending': outcome['pending'], 'batch': outcome['batch']}}), flush=True)
            if any(m['symbol'] in selected and any(t in ' '.join(m.get('reasons', [])).lower()
                   for t in ('429', '403', '402', 'cooldown', '限流')) for m in pool['members']):
                return
        except Exception as exc:
            print(json.dumps({'qqq_close_repair_error': str(exc)[-300:]}), flush=True)
            return
