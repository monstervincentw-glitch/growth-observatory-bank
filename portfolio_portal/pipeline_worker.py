"""One daily research writer shared by both sites; no private ledger in inputs."""
from __future__ import annotations
import base64
from datetime import datetime, timezone
import gzip
import hashlib
import shutil
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import time
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

BOOK = "1I9Alvyhg4UZXi-AdylJN0pjiLHSMzZUleFK0vsXG1K0"
ROOT = Path(__file__).resolve().parent.parent
STATUS = ["market", "session_date", "status", "stage", "completed", "expected", "attempts",
          "at", "error", "next_retry", "financial_reused", "financial_refreshed", "batch"]
RUNTIME = ["scope", "part", "parts", "sha256", "payload"]
LIVE_MACRO_POLICY = "post-release-20261121"
BASIS_POLICY = json.loads((ROOT / "engine" / "split-basis-policy.json").read_text())
BASIS_PREFIX = "CORPORATE_ACTION_BASIS_UNVERIFIED:"


def macro_refresh_required(macro, clock=None):
    """Local date comparison only; a successful batch makes no source request."""
    from datetime import timedelta
    local = (clock or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    available = local.date() if local.hour >= 17 else local.date() - timedelta(days=1)
    target = min(macro["marketAsOf"], available.isoformat())
    return (macro.get("liveMacroPolicy") != LIVE_MACRO_POLICY or
            macro.get("macro_vintage_date", "") < target)


def now():
    return datetime.now(timezone.utc).isoformat()


def merge_runtime(state, incoming):
    """Commit successful symbol checkpoints without discarding retained ones."""
    merged = dict(incoming)
    for key in ("bars", "financialVersions", "providerCooldowns"):
        if key in incoming:
            merged[key] = {**state.get(key, {}), **incoming[key]}
    state.update(merged)
    if isinstance(incoming.get("activeResearchSymbols"),list):
        active=set(incoming["activeResearchSymbols"])
        for key in ("bars","financialVersions"):
            state[key]={symbol:value for symbol,value in state.get(key,{}).items() if symbol in active}


def get_json(url):
    import source_cache
    saved=source_cache.read(url)
    if saved is not None:return saved
    if time.time()<source_cache.cooldown(url):raise RuntimeError('Public source cooldown')
    with urlopen(Request(url, headers={"User-Agent": "GrowthObservatory/1.0 daily research"}), timeout=30) as response:
        data = response.read(20_000_001)
    if len(data) > 20_000_000:
        raise ValueError("Source response too large")
    value=json.loads(data)
    source_cache.save(url,value)
    return value


def ensure_node():
    """Pin the official runtime; download once per deployment, with its checksum."""
    target = ROOT / ".runtime" / "node"
    if target.exists():
        return str(target)
    version = "24.11.1"
    name = f"node-v{version}-linux-x64.tar.xz"
    origin = f"https://nodejs.org/dist/v{version}/"
    with urlopen(origin + "SHASUMS256.txt", timeout=30) as response:
        checks = dict(line.split()[::-1] for line in response.read().decode().splitlines() if line.strip())
    target.parent.mkdir(exist_ok=True)
    # Stream to disk: retaining the archive, decompressed tar and executable
    # together can consume most of a 512MiB instance during cold start.
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        download = Path(directory) / name
        digest, total = hashlib.sha256(), 0
        with urlopen(origin + name, timeout=60) as response, download.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                total += len(chunk)
                if total > 80_000_000:
                    raise ValueError("Official Node download too large")
                digest.update(chunk)
                output.write(chunk)
        if digest.hexdigest() != checks.get(name):
            raise ValueError("Official Node checksum failed")
        executable = Path(directory) / "node"
        with tarfile.open(download, mode="r|xz") as archive:
            for member in archive:
                if member.name == f"node-v{version}-linux-x64/bin/node" and member.isfile():
                    with archive.extractfile(member) as source, executable.open("wb") as output:
                        shutil.copyfileobj(source, output, length=1024 * 1024)
                    break
            else:
                raise ValueError("Official Node executable missing")
        executable.chmod(0o755)
        executable.replace(target)
    return str(target)


def unpack(rows):
    if rows[0] != RUNTIME:
        raise ValueError("Runtime header mismatch")
    groups = {}
    for row in rows[1:]:
        if not row or not row[0]:
            continue
        scope, part, count, digest, text = row
        groups.setdefault(scope, []).append((int(part), int(count), digest, text))
    result = {}
    for scope, records in groups.items():
        records.sort()
        if [r[0] for r in records] != list(range(1, len(records) + 1)) or any(r[1] != len(records) for r in records):
            raise ValueError("Incomplete runtime checkpoint")
        raw = gzip.decompress(base64.b64decode("".join(r[3] for r in records)))
        if any(r[2] != hashlib.sha256(raw).hexdigest() for r in records):
            raise ValueError("Runtime checksum mismatch")
        result[scope] = json.loads(raw)
    return result


def pack(value):
    rows = [RUNTIME]
    for scope, item in sorted(value.items()):
        raw = json.dumps(item, separators=(",", ":"), ensure_ascii=False).encode()
        encoded = base64.b64encode(gzip.compress(raw)).decode()
        chunks = [encoded[i:i + 18000] for i in range(0, len(encoded), 18000)]
        digest = hashlib.sha256(raw).hexdigest()
        rows.extend([scope, index, len(chunks), digest, chunk] for index, chunk in enumerate(chunks, 1))
    return rows


def write_rows(book, rectangle, rows):
    if rectangle == "pipeline_runtime!A1:E500":
        if len(rows) > 500:
            raise ValueError("Runtime checkpoint row limit")
        rows = rows + [["", "", "", "", ""]] * (500 - len(rows))
    book.values_update(rectangle, params={"valueInputOption": "RAW"}, body={"values": rows})


def tab(book, name, headers, rows=500):
    from gspread.exceptions import WorksheetNotFound
    try:
        result = book.worksheet(name)
    except WorksheetNotFound:
        result = book.add_worksheet(name, rows=rows, cols=len(headers))
        write_rows(book, f"'{name}'!A1", [headers])
    actual = book.values_get(f"'{name}'!A1:{chr(64 + len(headers))}1").get("values", [])
    if actual != [headers]:
        raise ValueError(name + " header mismatch")
    return result


def finance_versions(rows):
    result = {}
    for row in rows:
        symbol = str(row.get("symbol", row.get("公司代號", row.get("SecuritiesCompanyCode", "")))).strip()
        if not symbol:
            continue
        period = row.get("period")
        if not period:
            year = int(row.get("年度", row.get("Year"))) + 1911
            quarter = int(row.get("季別", row.get("Season")))
            period = f"{year}-{quarter * 3:02d}-{'31' if quarter in (1, 4) else '30'}"
        revenue = str(row.get("revenue", row.get("營業收入", ""))).replace(",", "")
        operating = str(row.get("operatingProfit", row.get("營業利益（損失）", ""))).replace(",", "")
        # Fingerprints detect a new version; they do not replace the saved audit.
        result[symbol] = {"period": period, "token": "|".join((period, revenue, operating))}
    return result


def latest_finance(runtime, market, day, seed):
    if market == "US":
        return {}
    if seed["officialDay"] == day:
        return seed["TW"]["financialVersions"]
    if runtime.get("officialDay") == day:
        return runtime["financialVersions"]
    rows = []
    # These are the SAME two bulk official sources already used by this project.
    for url in ("https://openapi.twse.com.tw/v1/opendata/t187ap06_L_ci",
                "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap06_O_ci"):
        rows.extend(get_json(url))
    tracked = set(seed["TW"]["financialVersions"])
    rows = [r for r in rows if str(r.get("公司代號", r.get("SecuritiesCompanyCode", ""))).strip() in tracked]
    versions = finance_versions(rows)
    # Income-period equality alone cannot detect cash-flow corrections. Reuse
    # the project's existing official material-announcement feeds as a version
    # change signal, then let the original financial provider refresh the data.
    checked = runtime.get("financialCheckedAt", seed["TW"].get("financialCheckedAt", ""))
    notices = []
    for url in ("https://openapi.twse.com.tw/v1/opendata/t187ap04_L",
                "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O"):
        notices.extend(get_json(url))
    changed = {}
    for row in notices:
        symbol = str(row.get("公司代號", row.get("SecuritiesCompanyCode", ""))).strip()
        title = str(row.get("主旨", row.get("主旨 ", "")))
        if symbol not in tracked or not any(word in title for word in ("財務報告", "財報", "現金流量", "重編")):
            continue
        raw_day = str(row.get("發言日期", "")).replace("/", "").replace("-", "")
        if len(raw_day) == 7:
            raw_day = str(int(raw_day[:3]) + 1911) + raw_day[3:]
        raw_time = str(row.get("發言時間", "00:00:00")).replace(":", "").zfill(6)
        try:
            instant = datetime.strptime(raw_day + raw_time, "%Y%m%d%H%M%S").replace(
                tzinfo=ZoneInfo("Asia/Taipei")).astimezone(timezone.utc).isoformat()
        except ValueError:
            raise ValueError("官方財報公告時間格式異常：" + symbol)
        if instant > checked:
            changed.setdefault(symbol, []).append(instant + "|" + title)
    for symbol, version in versions.items():
        saved = runtime.get("financialVersions", {}).get(symbol, {})
        notice = saved.get("notice", "")
        if symbol in changed:
            notice = hashlib.sha256("|".join(sorted(changed[symbol])).encode()).hexdigest()
        version["notice"] = notice
        if notice:
            version["token"] += "|" + notice
    return versions


def include_partial_batches(book, quotes):
    # market_latest contains only complete captures. Read lightweight metadata
    # so a new partial capture cannot leave every other stock on yesterday.
    rows=book.values_get('market_quote_batches!A1:H1000').get('values',[])
    for market in ('US','TW'):
        choices=[(r[1],r[7],n) for n,r in enumerate(rows[1:],2)
                 if len(r)>=8 and r[0]==market and r[2] in ('REFERENCE_QUOTES_COMPLETE','PARTIAL_REFERENCE_QUOTES')]
        if not choices:continue
        day,_,index=max(choices)
        if day<=quotes.get(market,{}).get('day',''):continue
        values=book.values_get(f'market_quote_batches!I{index}').get('values',[])
        if values and values[0]:
            batch=json.loads(values[0][0])
            if batch.get('market')==market and batch.get('day')==day:quotes[market]=batch
    return quotes


def basis_quarantined(stock):
    return bool(stock["key"] in BASIS_POLICY and
                str(stock.get("sourceError") or "").startswith(BASIS_PREFIX) and
                stock.get("integrity") is False and not stock.get("researchRank") and
                stock.get("features", {}).get("price_sales") is None)


def usable_bank_close(block):
    if block["macro"].get("marketComplete"):
        return True
    coverage = block["macro"].get("quoteCoverage") or {}
    affected = set(coverage.get("affected") or [])
    pool=block["macro"].get("researchPool") or {}
    if pool.get("selectionPolicy")=="qqq-current-v1":
        affected.intersection_update(pool["latestQQQSymbols"])
        if not affected:return True
    blocked = [stock for stock in block["stocks"] if stock["symbol"] in affected]
    return bool(affected and len(blocked) == len(affected) and
                all(basis_quarantined(stock) and stock["priceDate"] == block["macro"]["marketAsOf"]
                    for stock in blocked))


def bank_engine(node, payload):
    with tempfile.TemporaryDirectory(prefix="daily-research-") as directory:
        source, target = Path(directory) / "input.json", Path(directory) / "output.json"
        source.write_text(json.dumps(payload))
        environment = dict(os.environ, NODE_USE_ENV_PROXY="1")
        node = node or ensure_node()
        result = subprocess.run([node, "--max-old-space-size=192", str(ROOT / "engine/pipeline-job.mjs"),
                                 str(source), str(target)], cwd=ROOT, env=environment,
                                capture_output=True, text=True, timeout=600)
        if result.returncode:
            raise RuntimeError((result.stderr or result.stdout)[-1500:])
        return json.loads(target.read_text())


def repair_saved_bank_basis(book, node, entry):
    """One idempotent archival repair, before any market quote/filing requests."""
    from research import decode_envelope
    us = entry["snapshot"]["markets"]["US"]
    day = us["macro"]["marketAsOf"]
    pending = any(stock["key"] in BASIS_POLICY and
                  stock["priceDate"] == day and day >= BASIS_POLICY[stock["key"]]["tradingDate"] and
                  (not stock.get("sourceError") or str(stock.get("sourceError")).startswith(BASIS_PREFIX)) and
                  not basis_quarantined(stock) for stock in us["stocks"])
    if not pending:
        return entry
    result = bank_engine(node, {"repairBankBasisOnly": True, "prior": {"snapshot": entry["snapshot"]}})
    if result.get("unchanged"):
        return entry
    incoming = decode_envelope(result["rows"])
    if (incoming["snapshot"]["markets"]["TW"] != entry["snapshot"]["markets"]["TW"] or
            incoming["snapshot"]["markets"]["US"]["macro"]["marketAsOf"] != day or len(result["rows"]) > 300):
        raise ValueError("拆股重發不得修改其他市場或交易日")
    status = book.values_get("pipeline_status!A2:M2").get("values", [])
    if not status or status[0][:2] != ["US", day]:
        raise RuntimeError("美股批次狀態已變動，等下一次接續")
    row = list(status[0]) + [""] * (len(STATUS) - len(status[0]))
    coverage = result["coverage"]
    row[2:6] = ["PARTIAL", "share_basis_repair", coverage["updated"], coverage["expected"]]
    row[7:9] = [now(), json.dumps(coverage, ensure_ascii=False)]
    row[12] = incoming["batch"]
    current = decode_envelope(book.values_get("bank_snapshot!A1:E300").get("values", []))
    if current["checksum"] != entry["checksum"]:
        raise RuntimeError("拆股重發期間已有較新批次，等下一次接續")
    padded = result["rows"] + [["", "", "", "", ""]] * (300 - len(result["rows"]))
    book.values_batch_update({"valueInputOption": "RAW", "data": [
        {"range": "bank_snapshot!A1:E300", "values": padded},
        {"range": "pipeline_status!A2:M2", "values": [row]},
    ]})
    saved = decode_envelope(book.values_get("bank_snapshot!A1:E300").get("values", []))
    status = book.values_get("pipeline_status!A2:M2").get("values", [])
    if saved["checksum"] != incoming["checksum"] or not status or status[0][12] != incoming["batch"]:
        raise RuntimeError("拆股批次無法讀回確認")
    print(json.dumps({"pipeline": "bank_share_basis_repaired", "market": "US", "day": day,
                      "batch": incoming["batch"], "checksum": incoming["checksum"]}), flush=True)
    return saved


def refresh_pool_members(book, node, initial=None):
    from research import decode_envelope
    from pool_check import envelope
    from shared.pool_membership import collectible_members
    # Each group checkpoints its budget before I/O. At most 64 unique members/day,
    # eight at a time; no repeated member request after a worker restart.
    for group in range(8):
        entry=initial if group==0 and initial is not None else decode_envelope(book.values_get("bank_snapshot!A1:E300").get("values",[]))
        block=entry["snapshot"]["markets"]["US"]
        pool=block["macro"].get("researchPool")
        day=block["macro"]["marketAsOf"]
        available=collectible_members(pool,day)
        if not available:return
        today=datetime.now(ZoneInfo("Asia/Taipei")).date().isoformat()
        used=pool.get("collectionGroups",0) if pool.get("collectionBudgetDay")==today else 0
        if used>=8:return
        selected=available[:8]
        reserved=[m['symbol'] for m in selected]
        for m in selected:m['lastAttemptDay']=day
        pool.update(collectionBudgetDay=today,collectionGroups=used+1)
        checkpoint=envelope(entry["snapshot"])
        write_rows(book,"bank_snapshot!A1:E300",checkpoint+[["","","","",""]]*(300-len(checkpoint)))
        try:
            node=node or ensure_node()
            with tempfile.TemporaryDirectory() as folder:
                source=Path(folder)/"input.json";target=Path(folder)/"output.json"
                source.write_text(json.dumps({"snapshot":entry["snapshot"],"reservedSymbols":reserved}))
                subprocess.run([node,"--max-old-space-size=192",str(ROOT/"engine/pool-job.mjs"),str(source),str(target)],cwd=ROOT,check=True,timeout=600)
                outcome=json.loads(target.read_text())
            if outcome.get("unchanged"):
                print(json.dumps({"qqq_pool_deferred":{"reason":outcome.get("reason","NO_WORK"),"reserved":len(reserved)}}),flush=True)
                return
            decode_envelope(outcome["rows"])
            latest=decode_envelope(book.values_get("bank_snapshot!A1:E300").get("values",[]))
            if latest["checksum"]!=decode_envelope(checkpoint)["checksum"]:raise RuntimeError("股票池收集期間出現較新發布，保留較新批次")
            rows=outcome["rows"]
            write_rows(book,"bank_snapshot!A1:E300",rows+[["","","","",""]]*(300-len(rows)))
            print(json.dumps({"qqq_pool":{"collected":outcome["collected"],"pending":outcome["pending"],"batch":outcome["batch"]}}),flush=True)
            # Throttling stops this day's acquisition rather than cycling groups.
            state=outcome["snapshot"]["markets"]["US"]["macro"]["researchPool"]
            if any(m.get("lastAttemptDay")==day and any(t in " ".join(m.get("reasons",[])).lower() for t in ("429","403","cooldown","限流")) for m in state["members"]):return
        except Exception as exc:
            print(json.dumps({"qqq_pool_error":type(exc).__name__}),flush=True)
            return


def run_cycle(client, node, seed):
    from research import decode_envelope
    failed = False
    book = client.open_by_key(BOOK)
    # Check the saved cohort independently of quote refresh. A completed close
    # must not suppress the daily membership audit. No second scheduler/writer.
    from pool_check import audit, envelope as pool_envelope
    checked_entry = decode_envelope(book.values_get("bank_snapshot!A1:E300").get("values", []))
    checked_entry = repair_saved_bank_basis(book, node, checked_entry)
    audited = audit(checked_entry["snapshot"], now())
    from shared.qqq_pool import audit_qqq
    qqq_audit = audit_qqq(audited or checked_entry["snapshot"], now())
    audited = qqq_audit or audited
    if audited is not None:
        if qqq_audit is not None:
            # Recompute membership-dependent percentiles offline before publication.
            # This path performs zero price, SEC, or macro requests.
            node=node or ensure_node()
            with tempfile.TemporaryDirectory() as folder:
                source=Path(folder)/"membership.json";target=Path(folder)/"selection.json"
                source.write_text(json.dumps(audited))
                subprocess.run([node,str(ROOT/"engine/research-selection.mjs"),str(source),str(target)],cwd=ROOT,check=True,timeout=90)
                audited=json.loads(target.read_text())["snapshot"]
        rows = pool_envelope(audited)
        incoming = decode_envelope(rows)
        latest = decode_envelope(book.values_get("bank_snapshot!A1:E300").get("values", []))
        if latest["checksum"] != checked_entry["checksum"]:
            raise RuntimeError("股票池檢核期間已有較新批次，等下次接續")
        write_rows(book, "bank_snapshot!A1:E300", rows + [["", "", "", "", ""]] * (300 - len(rows)))
        print(json.dumps({"pool_check": {market: incoming["snapshot"]["markets"][market]["macro"]["poolCheck"]["status"]
                                       for market in ("US", "TW")}}), flush=True)
    rows = book.values_get("market_latest!A1:I3").get("values", [])
    if not rows:
        return
    quotes = {row[0]: json.loads(row[8]) for row in rows[1:] if len(row) == 9 and row[8]}
    quotes=include_partial_batches(book,quotes)
    current_entry = decode_envelope(book.values_get("bank_snapshot!A1:E300").get("values", []))
    from taiwan_capture import recover_quotes
    recovered = recover_quotes(book, current_entry["snapshot"]["markets"]["TW"],
                               quotes.get("TW"), get_json, tab, write_rows)
    if recovered:
        quotes["TW"] = recovered
    from shared.pool_membership import CONTRACT as POOL_CONTRACT
    active_qqq=set((current_entry["snapshot"]["markets"]["US"]["macro"].get("researchPool") or {}).get("latestQQQSymbols",POOL_CONTRACT["baselineSymbols"]["US"]))
    needs_us_live = any(stock["symbol"] in active_qqq and stock["symbol"] in POOL_CONTRACT["baselineSymbols"]["US"] and not stock.get("marketEvent") and stock["financial"].get("date_basis") != "LIVE_OBSERVED_SEC"
                        for stock in current_entry["snapshot"]["markets"]["US"]["stocks"])
    if not needs_us_live and all(usable_bank_close(current_entry["snapshot"]["markets"][market]) and batch["day"] <= current_entry["snapshot"]["markets"][market]["macro"]["marketAsOf"]
           and not macro_refresh_required(current_entry["snapshot"]["markets"][market]["macro"])
           for market, batch in quotes.items()):
        return  # No history downloads, checkpoint reads, or source requests after success.
    tab(book, "pipeline_runtime", RUNTIME)
    tab(book, "pipeline_status", STATUS, 20)
    stored = book.values_get("pipeline_runtime!A1:E500").get("values", [RUNTIME])
    checkpoints = unpack(stored) if len(stored) > 1 else {m: dict(seed[m]) for m in ("US", "TW")}
    for market in ("US", "TW"):
        if market not in quotes:
            continue
        batch = quotes[market]
        entry = decode_envelope(book.values_get("bank_snapshot!A1:E300").get("values", []))
        day, state = batch["day"], checkpoints.setdefault(market, seed[market])
        cutoff = entry["snapshot"]["markets"][market]["macro"]["marketAsOf"]
        refresh_financial = market == "US" and needs_us_live
        macro_only = day == cutoff and usable_bank_close(entry["snapshot"]["markets"][market]) and not refresh_financial and macro_refresh_required(
            entry["snapshot"]["markets"][market]["macro"])
        if day <= cutoff and usable_bank_close(entry["snapshot"]["markets"][market]) and not refresh_financial and not macro_only:
            continue
        if not macro_only and not state.get("bars"):
            archived = get_json(seed[market]["historySeed"])
            state["bars"] = {symbol: q["bars"] for symbol, q in archived["quotes"].items()}
        if state.get("attemptDay") != day:
            state.update(attemptDay=day, attempts=0, nextRetry=0)
        if market == "TW":
            from taiwan_capture import slot_at, next_slot
            clock = datetime.now(ZoneInfo("Asia/Taipei"))
            slot = slot_at(clock)
            slots = state.get("engineSlots", []) if state.get("engineSlotsDay") == day else []
            if day == clock.date().isoformat() and (not slot or slot in slots):
                failed = True  # Deferred work is not a completed publication.
                continue
            if day == clock.date().isoformat():
                state.update(engineSlotsDay=day, engineSlots=slots + [slot])
            elif state.get("attempts", 0) >= 3 or time.time() < state.get("nextRetry", 0):
                failed = True
                continue
        elif state.get("attempts", 0) >= 3 or time.time() < state.get("nextRetry", 0):
            from reference_repair_retry import authorize_retry
            previous=book.values_get("pipeline_status!A2:M2").get("values",[])
            previous_error=str(previous[0][8]) if previous and len(previous[0])>8 else ""
            repaired=authorize_retry(state,market,day,previous_error,now(),ROOT/"data/reference-close-evidence.json")
            if not repaired:
                failed = True
                continue
        state["attempts"] += 1
        state["nextRetry"] = time.time() + 20 * 60
        if market == "TW" and day == clock.date().isoformat():
            state["nextRetry"] = next_slot(clock)
        # Persist attempt before doing network work; restarts cannot reset limits.
        write_rows(book, "pipeline_runtime!A1:E500", pack(checkpoints))
        def status(result, stage, error="", outcome=None):
            row = [market, day, result, stage, ((outcome or {}).get("coverage",{}).get("updated",len(batch["quotes"]))) if result in ("COMPLETE","PARTIAL") else 0,
                   batch["expected"], state["attempts"], now(), error[:500],
                   state.get("nextRetry", 0), (outcome or {}).get("financialReused", ""),
                   (outcome or {}).get("financialRefreshed", ""), (outcome or {}).get("batch", "")]
            write_rows(book, f"pipeline_status!A{2 if market == 'US' else 3}:M{2 if market == 'US' else 3}", [row])
        status("RUNNING", "macro_refresh" if macro_only else "daily_update")
        try:
            versions = {} if macro_only else latest_finance(state, market, day, seed)
            payload = {"market": market, "batch": batch, "prior": {"snapshot": entry["snapshot"]},
                       "runtime": state, "financialVersions": versions, "refreshFinancial": refresh_financial,
                       "macroOnly": macro_only}
            outcome = bank_engine(node, payload)
            if outcome.get("unchanged"):
                continue
            if outcome.get("noProgress"):
                failed = True
                merge_runtime(state, outcome["runtime"])
                write_rows(book, "pipeline_runtime!A1:E500", pack(checkpoints))
                outcome["batch"] = entry["batch"]
                status("PARTIAL", "retained_no_progress", json.dumps(outcome["coverage"],ensure_ascii=False), outcome)
                print(json.dumps({"pipeline":"retained","market":market,"day":day,
                                  "batch":entry["batch"],"updated":0}),flush=True)
                continue
            incoming = decode_envelope(outcome["rows"])
            if incoming["snapshot"]["markets"][market]["macro"]["marketAsOf"] != day:
                raise ValueError("Calculated session does not match captured prices")
            # Compare again immediately before publication, preventing a stale
            # worker from rolling back another market or a newer publication.
            current = decode_envelope(book.values_get("bank_snapshot!A1:E300").get("values", []))
            if current["checksum"] != entry["checksum"]:
                raise RuntimeError("研究批次已由其他工作更新，等下一次接續")
            status("RUNNING", "publishing")
            padded = outcome["rows"] + [["", "", "", "", ""]] * (300 - len(outcome["rows"]))
            write_rows(book, "bank_snapshot!A1:E300", padded)
            partial=outcome.get("coverage",{}).get("retained",0)>0
            if partial:
                # Known valuation quarantine is stable until another close or
                # verified share evidence; repeating quotes cannot resolve it.
                failed = failed or not usable_bank_close(incoming["snapshot"]["markets"][market])
                merge_runtime(state, outcome["runtime"])
            elif macro_only:
                merge_runtime(state, outcome["runtime"])
                state.update(nextRetry=0)
            else:
                checked_at = (seed["TW"].get("financialCheckedAt") if market == "TW" and seed["officialDay"] == day else now())
                merge_runtime(state, outcome["runtime"])
                state.update(officialDay=day, financialCheckedAt=checked_at,
                             attempts=state["attempts"], nextRetry=0)
            write_rows(book, "pipeline_runtime!A1:E500", pack(checkpoints))
            status("PARTIAL" if partial else "COMPLETE", "published",
                   error=json.dumps(outcome.get("coverage",{}),ensure_ascii=False) if partial else "", outcome=outcome)
            print(json.dumps({"pipeline": "published", "market": market, "day": day,
                              "count": len(batch["quotes"]), "batch": outcome["batch"]}), flush=True)
        except Exception as error:
            failed = True
            status("FAILED", "macro_refresh" if macro_only else "daily_update", str(error))
            print(json.dumps({"pipeline": "failed", "market": market, "day": day,
                              "error": str(error)[:500]}), flush=True)

    return not failed


def run_once():
    """Held values publish first; bank failures cannot cancel private results."""
    from storage import sheets_client
    from background_jobs import market_slot
    from held_updates import run,latest_close
    from vgt_sync import sync
    scope=market_slot(datetime.now(timezone.utc)) or datetime.now(ZoneInfo('Asia/Taipei')).date().isoformat()+'-startup'
    os.environ['PUBLIC_INPUT_CACHE_SCOPE']=scope
    from source_cache import cleanup
    cleanup()
    client=sheets_client(json.loads(os.environ['GOOGLE_SERVICE_ACCOUNT_JSON']))
    held={'complete':False,'nextRetry':time.time()+900,'market_dates':{m:latest_close(m)for m in ('US','TW')}}
    try:
        held=run(client=client,slot=scope)
    except Exception as error:
        print(json.dumps({'held_update_error':type(error).__name__}),flush=True)
    bank=False
    try:
        seed=json.loads((Path(__file__).parent/'pipeline_seed.json').read_text())
        bank=run_cycle(client,None,seed) is not False
    except Exception as error:
        print(json.dumps({'bank_update_error':type(error).__name__}),flush=True)
    try:
        vgt=sync(client,held.get('market_dates',{}).get('US') or latest_close('US'),get_json)
    except Exception as error:
        vgt={'status':'PENDING','error':type(error).__name__}
    print(json.dumps({'vgt_sync':vgt}),flush=True)
    try:
        refresh_pool_members(client.open_by_key(BOOK),None)
    except Exception as error:
        print(json.dumps({'qqq_pool_error':type(error).__name__}),flush=True)
    try:
        from closing_auction_repair import run as repair_missing_closes
        repair_missing_closes(client.open_by_key(BOOK))
    except Exception as error:
        print(json.dumps({'qqq_close_repair_error':type(error).__name__}),flush=True)
    complete=bool(held.get('complete')) and bank and vgt['status']=='COMPLETE'
    report={'complete':complete,'nextRetry':held.get('nextRetry',time.time()+900)}
    if os.environ.get('PRIVATE_JOB_RESULT_PATH'):
        Path(os.environ['PRIVATE_JOB_RESULT_PATH']).write_text(json.dumps(report))
    if not complete:raise SystemExit(2)


if __name__ == "__main__":
    run_once()

