import {activeResearch,archiveOutside} from './active-research.mjs';
import {BASE_US} from '../shared/pool-membership.mjs';
import {installSourceCache} from './source-cache.mjs';
const sourceCache=installSourceCache();
// Daily transport adapter. Strategy calculations remain in the existing engine.
import {readFile, writeFile} from 'node:fs/promises';
import {yahoo, yahooReference, refreshMacro, refreshInstrument, priceFeatures, confirmedInactive} from './providers.ts';
import {evaluate, rankInstruments} from './rules.ts';
import {project, envelope} from './project.mjs';
import {verifyMarketInputs, requirePublishable} from './publication.mjs';
import {validateResearch} from '../shared/research-validator.mjs';
import {reconcileClose} from './close-agreement.mjs';
import {refreshIsolated, coverageFor} from './partial-quotes.mjs';
import {sameCloseReusable} from './quality.ts';
import {applyBankShareBasisGate, preSplitCompleteDate} from './split-basis.mjs';

export function reconcilePipelineClose(result, quote, context) {
  if(!quote || quote.priceDate!==context.cutoff || quote.currency!==(context.market==='TW'?'TWD':'USD'))
    throw Error('個股參考行情缺漏或日期、幣別不符');
  let agreement;
  try { agreement=reconcileClose(result.close,quote.close); }
  catch(error) { throw Error('Google 與歷史行情收盤不一致：'+result.symbol+' '+error.message); }
  // Same-close snapshots already contain validated history/features. Do not
  // fabricate bars or rerun technical calculations when the provider reuses one.
  if(result.priceValidation?.mode==='same_close_snapshot' && sameCloseReusable(result,context.cutoff)) {
    result.close=agreement.close;
    result.priceValidation={...result.priceValidation,...agreement};
    return result;
  }
  const last=result._bars?.at(-1);
  if(!last || last.date!==context.cutoff)throw Error('尚無目標交易日的已驗證歷史行情');
  const adjustment=last.adjClose/last.close;
  if(!Number.isFinite(adjustment)||adjustment<=0)throw Error('歷史行情還原係數無效');
  last.close=agreement.close;last.adjClose=agreement.close*adjustment;
  result.close=agreement.close;
  result.history=result._bars.slice(-90).map(b=>({date:b.date,close:b.adjClose}));
  result.features={...result.features,...priceFeatures(result._bars,context.benchmarks[result.benchmark]||context.benchmarks[context.market==='TW'?'0052':'QQQ'])};
  result.priceSource='Google Finance／交易所行情；既有歷史行情來源';
  result.priceValidation={...result.priceValidation,...agreement};
  return result;
}

function rankBank(stocks, macro, day) {
  const scores = rankInstruments(stocks, macro, day).filter(s => s.rankScore !== null)
    .sort((a, b) => b.rankScore - a.rankScore || a.key.localeCompare(b.key));
  const ranks = new Map(scores.map((s, i) => [s.key, {rank: i + 1, score: s.rankScore,
    detail: s.rankDetail, date: day, archived: false, divergence: evaluate(s, macro).divergence}]));
  return stocks.map(s => ({...s, evaluation: evaluate(s, macro), researchRank: ranks.get(s.key) || null}));
}

// Read/re-project the current verified close only; never call a price or
// financial provider here. Other-market rows, chart data and jobs stay intact.
export function repairBankShareBasis(prior, clock = new Date()) {
  const before = prior.markets.US;
  const day = before.macro.marketAsOf;
  const guarded = before.stocks.map(s => applyBankShareBasisGate(s, day));
  if (guarded.every((s, i) => s === before.stocks[i])) return {unchanged:true};
  const at = clock.toISOString();
  const coverage = coverageFor(guarded, day,
    [before.macro.quoteCoverage?.lastCompleteDate || before.macro.marketAsOf,
      ...guarded.map(preSplitCompleteDate).filter(Boolean)].sort()[0]);
  const macro = {...before.macro, quoteCoverage:coverage, marketComplete:coverage.retained===0,
    lastMarketPublishedAt:at, warning:coverage.retained?'部分個股資料待核對，其他已驗證個股正常更新':null};
  const snapshot = {...prior, generatedAt:at, markets:{...prior.markets, US:{
    ...before, macro, stocks:rankBank(guarded,macro,day)}}};
  validateResearch(snapshot);
  const packed = envelope(snapshot);
  return {schema:1, market:'US', day, snapshot, rows:packed.rows, batch:packed.id,
    checksum:packed.checksum, coverage, generatedAt:at};
}

export async function refreshMacroOnly(input,fetchMacro=refreshMacro,clock){
  const {market,batch,prior}=input;
  const candidate = market === 'US' ? repairBankShareBasis(prior.snapshot, clock || new Date()) : {unchanged:true};
  const snapshot = structuredClone(candidate.unchanged ? prior.snapshot : candidate.snapshot);
  const before = snapshot.markets[market];
  checkQuotes(input,before);
  if(batch.day!==before.macro.marketAsOf)throw Error('總經補更只能沿用同一完整行情日');
  const macro=await fetchMacro(batch.day,undefined,market,false,undefined,true);
  if(macro.status!=='vintage_verified'||macro.decision==='unknown')throw Error('總經補更未取得完整資料，保留原訊號');
  clock??=new Date();
  const at=clock.toISOString();
  macro.marketComplete=before.macro.marketComplete;
  if(before.macro.quoteCoverage)macro.quoteCoverage=before.macro.quoteCoverage;
  macro.lastMarketPublishedAt=at;
  if(before.macro.poolCheck)macro.poolCheck=before.macro.poolCheck;
  if(before.macro.researchPool)macro.researchPool=before.macro.researchPool;
  snapshot.generatedAt=at;
  snapshot.markets[market]={...snapshot.markets[market],macro,signalAt:at,
    stocks:before.stocks.map(stock=>({...stock,evaluation:evaluate(stock,macro,clock)}))};
  validateResearch(snapshot);
  const packed=envelope(snapshot);
  return {schema:1,market,day:batch.day,snapshot,rows:packed.rows,batch:packed.id,
    checksum:packed.checksum,financialReused:before.stocks.length,financialRefreshed:0,
    coverage:macro.quoteCoverage, runtime:{},generatedAt:at};
}

export function checkQuotes(input, before) {
  const {market, batch} = input;
  if (batch.market !== market || !['REFERENCE_QUOTES_COMPLETE','PARTIAL_REFERENCE_QUOTES'].includes(batch.status))
    throw Error('Google 行情批次尚未完整');
  const symbols = new Set(before.stocks.filter(s=>s.market!=="US"||BASE_US.includes(s.symbol)).map(s => s.symbol));
  if (batch.expected !== symbols.size || (new Set([...Object.keys(batch.quotes),...batch.inactive,...batch.missing]).size !== symbols.size || [...batch.inactive,...batch.missing].some(s=>!symbols.has(s))))
    throw Error('Google 行情股票池不符');
  for (const [symbol, q] of Object.entries(batch.quotes)) {
    if (!symbols.has(symbol)) throw Error('Google 行情代號不屬於股票池');
  }
  if (batch.day < before.macro.marketAsOf) throw Error('禁止行情日期倒退');
}

export async function calculate(input, progress = () => {}, providers = {}) {
  if (input.repairBankBasisOnly) return repairBankShareBasis(input.prior.snapshot);
  const {market, batch, prior, runtime} = input;
  const before = prior.snapshot.markets[market];
  checkQuotes(input, before);
  await sourceCache.restore(runtime.providerCooldowns);
  if(input.macroOnly)return refreshMacroOnly(input);
  if (batch.day === before.macro.marketAsOf && before.macro.marketComplete && !input.refreshFinancial) return {unchanged: true};
  const names = market === 'TW' ? ['0052'] : ['QQQ', 'SOXX', 'IGV'];
  const benchmarks = {};
  for (const name of names) {
    benchmarks[name] = await (providers.yahoo||yahooReference)(market === 'TW' ? '0052.TW' : name, market, batch.day);
    if (benchmarks[name].at(-1)?.date !== batch.day) throw Error('基準行情尚未到齊：' + name);
  }
  progress({stage: 'macro'});
  // Same original macro rules, including the already approved CPI overlay.
  const macro = await (providers.refreshMacro||refreshMacro)(batch.day, undefined, market, false, undefined, true);
  if (before.macro.poolCheck) macro.poolCheck = before.macro.poolCheck;
  if (before.macro.researchPool) macro.researchPool = before.macro.researchPool;
  const now = new Date().toISOString();
  macro.marketComplete = true;
  macro.lastMarketPublishedAt = now;
  const context = {market, cutoff: batch.day, benchmarks, macro, createdAt: now, liveFinancial: true};
  // Failed symbols must not erase successful checkpoints from earlier attempts.
  const stocks = [], bars = {...runtime.bars}, financialVersions = {...runtime.financialVersions};
  let reused = 0, changed = 0;
  const coreStocks=before.stocks.filter(s=>(market!=="US"||BASE_US.includes(s.symbol))&&activeResearch(s,before.macro));
  const groupSize = market === 'US' ? 1 : 3; // SEC facts stay within the existing free service's memory.
  for (let offset = 0; offset < coreStocks.length; offset += groupSize) {
    const results = await Promise.all(coreStocks.slice(offset, offset + groupSize).map(old => refreshIsolated(old, async () => {
      const inactive = confirmedInactive(old, batch.day);
      if (inactive) return inactive;
      // Daily version comparison, not a repeat financial audit. Preserve all
      // existing financial evidence and observation timestamps when unchanged.
      const version = input.financialVersions?.[old.symbol];
      const saved = runtime.financialVersions?.[old.symbol];
      const reuse = market === 'TW' && version && version.period === old.financial.latest_period &&
        version.token === saved?.token;
      if (market === 'TW' && !version) throw Error('最新財報來源未涵蓋：' + old.symbol);
      const result = await (providers.refreshInstrument||refreshInstrument)(old, context, Boolean(reuse), runtime.bars?.[old.symbol] || []);
      reconcilePipelineClose(result,batch.quotes[old.symbol],context);
      requirePublishable(verifyMarketInputs([{...result,evaluation:evaluate(result,macro)}],[old]));
      if (version) financialVersions[old.symbol] = version;
      if (reuse) reused++; else changed++;
      return applyBankShareBasisGate(result,batch.day);
    }, now, runtime.bars?.[old.symbol])));
    for (const row of results) {
      const {_bars, ...stock} = row;
      stocks.push(stock);
      if (_bars) bars[stock.symbol] = _bars;
    }
    progress({stage: 'instruments', completed: stocks.length, expected: before.stocks.length});
  }
  if(market==='US')for(const old of before.stocks.filter(s=>!BASE_US.includes(s.symbol)||!activeResearch(s,before.macro))){
    stocks.push(!activeResearch(old,before.macro)?archiveOutside(old,before.macro):old.priceDate===batch.day?old:{...old,integrity:false,sourceError:'QQQ 新增股票本日行情待補',researchRank:null});
  }
  macro.quoteCoverage=coverageFor(stocks,batch.day,before.macro.quoteCoverage?.lastCompleteDate||before.macro.marketAsOf);
  const activeResearchSymbols=market==='US'&&macro.researchPool?.selectionPolicy==='qqq-current-v1'?macro.researchPool.latestQQQSymbols:null;
  if(activeResearchSymbols)for(const values of [bars,financialVersions])for(const symbol of Object.keys(values))if(!activeResearchSymbols.includes(symbol))delete values[symbol];
  const checkpoint={bars,financialVersions,...(activeResearchSymbols?{activeResearchSymbols}:{}),providerCooldowns:{...runtime.providerCooldowns,...sourceCache.providerCooldowns},completedDay:macro.quoteCoverage.lastCompleteDate};
  // Save failure/cooldown progress without replacing a useful ranking by an
  // all-failed publication. Source failure is not a strategy exit event.
  if(macro.quoteCoverage.updated===0&&macro.quoteCoverage.retained>0)
    return {noProgress:true,market,day:batch.day,coverage:macro.quoteCoverage,runtime:checkpoint,financialReused:reused,financialRefreshed:changed};
  macro.marketComplete=macro.quoteCoverage.retained===0;
  if(!macro.marketComplete)macro.warning='部分個股行情待補，其他已驗證個股正常更新';
  const instruments = rankBank(stocks,macro,batch.day);
  requirePublishable(verifyMarketInputs(instruments.filter(s=>!s.sourceError), before.stocks));
  const job = {market, status: macro.marketComplete?'done':'partial', total: before.stocks.length, updated: macro.quoteCoverage.updated,
    failed: macro.quoteCoverage.retained, created_at: now, updated_at: now, retained: macro.quoteCoverage.retained, fallback: 0};
  const dashboard = {authenticated: false, storageReady: true, serverTime: now,
    jobs: [job, ...prior.snapshot.jobs].slice(0, 16),
    instruments: [...instruments, ...Object.entries(prior.snapshot.markets)
      .filter(([key]) => key !== market).flatMap(([, block]) => block.stocks)],
    macros: {...Object.fromEntries(Object.entries(prior.snapshot.markets).map(([key, b]) => [key, b.macro])), [market]: macro},
    strategySignalTimes: {...Object.fromEntries(Object.entries(prior.snapshot.markets).map(([key, b]) => [key, b.signalAt])), [market]: now}};
  const baseline = JSON.parse(await readFile(new URL('../data/tracking-baseline.json', import.meta.url)));
  const snapshot = project(dashboard, baseline, prior.snapshot.qa);
  for (const name of Object.keys(snapshot.markets)) {
    if (name !== market) snapshot.markets[name] = prior.snapshot.markets[name];
  }
  validateResearch(snapshot);
  const packed = envelope(snapshot);
  return {schema: 1, market, day: batch.day, snapshot, rows: packed.rows,
    batch: packed.id, checksum: packed.checksum, financialReused: reused, financialRefreshed: changed, coverage:macro.quoteCoverage,
    runtime: checkpoint, generatedAt: now};
}

if (process.argv[1] && new URL(import.meta.url).pathname === process.argv[1]) {
  const [inputPath, outputPath] = process.argv.slice(2);
  try {
    const result = await calculate(JSON.parse(await readFile(inputPath)), value =>
      console.log(JSON.stringify({pipeline: true, ...value})));
    await writeFile(outputPath, JSON.stringify(result));
  } catch (error) {
    console.error(JSON.stringify({pipeline: true, stage: 'failed', error: String(error.message).slice(0, 500)}));
    process.exitCode = 1;
  }
}

