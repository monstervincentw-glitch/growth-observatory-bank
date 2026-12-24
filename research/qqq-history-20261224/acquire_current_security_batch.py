"""Acquire only explicitly reviewed current-security windows, with a hard budget.

This never approves historical ticker continuity, valuation shares, or live entry.
Every attempt is journaled before I/O; interrupted and failed URLs are not retried.
"""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
import argparse
import hashlib
import json

ROOT = Path(__file__).resolve().parent

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def validate_chart(data, security, through):
    chart = data['chart']['result'][0]
    if chart['meta']['symbol'] != security['symbol']:
        raise ValueError('Chart symbol mismatch')
    stamps = chart['timestamp']
    if not stamps or len(stamps) != len(set(stamps)) or stamps != sorted(stamps):
        raise ValueError('Empty, duplicated or unsorted timestamps')
    days = [datetime.fromtimestamp(t, timezone.utc).astimezone(
        ZoneInfo('America/New_York')).date().isoformat() for t in stamps]
    if min(days) < security['acquire_from'] or max(days) > through:
        raise ValueError('Vendor returned observations outside the reviewed security window')
    quotes = chart['indicators']['quote'][0]
    if any(len(quotes[k]) != len(stamps) for k in ('open', 'close')):
        raise ValueError('Chart observations are misaligned')
    if not any(o is not None and c is not None for o, c in zip(quotes['open'], quotes['close'])):
        raise ValueError('No valid open/close observations')
    return {'first': min(days), 'last': max(days), 'observations': len(days)}

def validate_facts(data, security):
    if int(data.get('cik', -1)) != security['facts_cik'] or not data.get('facts'):
        raise ValueError('SEC company facts identity or contents mismatch')
    return {'cik': data['cik'], 'entity_name': data.get('entityName')}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('inputs', type=Path)
    parser.add_argument('--max-requests', type=int, default=5)
    args = parser.parse_args()
    if not 1 <= args.max_requests <= 5:
        raise SystemExit('This reviewed batch permits at most five provider requests')
    inputs = args.inputs.resolve()
    cache = inputs/'public-missing-prices'
    cache.mkdir(exist_ok=True)
    manifest_path = ROOT/'current-security-acquisition.json'
    manifest = json.loads(manifest_path.read_text())
    if manifest['scope'] != 'CURRENT_SECURITY_INPUT_ACQUISITION_ONLY':
        raise ValueError('Unexpected review scope')
    securities = manifest['securities']
    if len(securities) > 3 or len({s['symbol'] for s in securities}) != len(securities):
        raise ValueError('Invalid reviewed batch size')
    holdings_path = ROOT.parents[1]/'docs/qqq-holdings-20261222.json'
    current = {h['ticker']: h for h in json.loads(holdings_path.read_text())['holdings']}
    mapping_path = cache/'sec-company-tickers.json'
    mapping = {r['ticker']: r for r in json.loads(mapping_path.read_text()).values()}
    for s in securities:
        if (current[s['symbol']]['cusip'] != s['current_cusip'] or
                int(mapping[s['symbol']]['cik_str']) != s['facts_cik']):
            raise ValueError('Pinned holdings / SEC mapping differs from reviewed identity')
    out = ROOT/'results'
    ledger_path = out/'request-ledger.json'
    ledger = json.loads(ledger_path.read_text())
    batches = ledger.setdefault('acquisition_batches', [])
    failed_urls = {r['url'] for b in batches for r in b.get('requests', [])
                   if r.get('status') != 'SUCCESS'}
    blocked = {p for b in batches for p in b.get('blocked_providers', [])}
    batch = {'phase': '03_CURRENT_SECURITY_WINDOWS', 'status': 'RUNNING',
             'symbols': [s['symbol'] for s in securities], 'request_budget': args.max_requests,
             'external_requests': 0, 'requests': [], 'local_reuse': [],
             'manifest_sha256': digest(manifest_path),
             'holdings_sha256': digest(holdings_path), 'sec_mapping_sha256': digest(mapping_path)}
    batches.append(batch)

    def checkpoint():
        temp = ledger_path.with_suffix('.tmp')
        temp.write_text(json.dumps(ledger, ensure_ascii=False, indent=2)+'\n')
        temp.replace(ledger_path)
        (out/'acquisition-phase-03.json').write_text(json.dumps(batch, ensure_ascii=False, indent=2)+'\n')

    def fetch(url, target, provider, kind, security):
        validator = (lambda data: validate_chart(data, security, manifest['through'])) if kind == 'price' else (
            lambda data: validate_facts(data, security))
        if target.exists():
            validator(json.loads(target.read_text()))
            batch['local_reuse'].append({'symbol': security['symbol'], 'kind': kind,
                                         'path': target.name, 'sha256': digest(target)})
            checkpoint()
            return
        if provider in blocked or url in failed_urls:
            batch.setdefault('deferred', []).append({'symbol': security['symbol'], 'kind': kind,
                                                      'reason': 'PROVIDER_BLOCKED_OR_PREVIOUS_ATTEMPT'})
            checkpoint()
            return
        if batch['external_requests'] >= args.max_requests:
            batch.setdefault('deferred', []).append({'symbol': security['symbol'], 'kind': kind,
                                                      'reason': 'REQUEST_BUDGET'})
            checkpoint()
            return
        item = {'symbol': security['symbol'], 'provider': provider, 'kind': kind, 'url': url,
                'attempts': 1, 'status': 'STARTED_NO_AUTOMATIC_RETRY'}
        batch['requests'].append(item)
        batch['external_requests'] += 1
        counter = ledger['market_data_api_requests']
        counter[kind] = counter.get(kind, 0)+1
        checkpoint()
        try:
            agent = 'GrowthObservatory/1.0 public historical research' if provider == 'SEC' else 'Mozilla/5.0'
            with urlopen(Request(url, headers={'User-Agent': agent}), timeout=20) as response:
                raw = response.read()
            details = validator(json.loads(raw))
            temp = target.with_suffix('.part')
            temp.write_bytes(raw)
            temp.replace(target)
            item.update(status='SUCCESS', sha256=digest(target), bytes=len(raw), **details,
                        lineage_status='REVIEWED_CURRENT_WINDOW_ONLY_NOT_FULL_HISTORY',
                        acquire_from=security['acquire_from'], through=manifest['through'],
                        production_admission_approved=False)
            target.with_suffix(target.suffix+'.meta.json').write_text(json.dumps(item, indent=2)+'\n')
        except Exception as error:
            item.update(status='FAILED_NO_RETRY', error=str(error))
            if isinstance(error, HTTPError) and error.code in (402, 403, 429):
                blocked.add(provider)
        batch['blocked_providers'] = sorted(blocked)
        checkpoint()

    checkpoint()
    for security in securities:
        symbol = security['symbol']
        start = datetime.combine(date.fromisoformat(security['acquire_from']), datetime.min.time(), timezone.utc)
        end = datetime.combine(date.fromisoformat(manifest['through'])+timedelta(days=1), datetime.min.time(), timezone.utc)
        query = urlencode({'period1': int(start.timestamp()), 'period2': int(end.timestamp()),
                           'interval': '1d', 'events': 'div,splits'})
        fetch('https://query1.finance.yahoo.com/v8/finance/chart/'+quote(symbol)+'?'+query,
              cache/f'{symbol}_chart.json', 'Yahoo', 'price', security)
        target = cache/f'{symbol}_facts.json'
        if security.get('reuse_facts') and not target.exists():
            source = inputs/security['reuse_facts']
            raw = source.read_bytes()
            details = validate_facts(json.loads(raw), security)
            target.write_bytes(raw)
            record = {'symbol': symbol, 'kind': 'financial', 'source': security['reuse_facts'],
                      'sha256': digest(source), 'scope': security['facts_scope'], **details,
                      'production_admission_approved': False}
            batch['local_reuse'].append(record)
            target.with_suffix('.json.meta.json').write_text(json.dumps(record, indent=2)+'\n')
            checkpoint()
        else:
            fetch(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{security['facts_cik']:010d}.json",
                  target, 'SEC', 'financial', security)
    batch['status'] = 'COMPLETE'
    batch['successes'] = sum(r['status'] == 'SUCCESS' for r in batch['requests'])
    checkpoint()
    print(json.dumps(batch, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()
