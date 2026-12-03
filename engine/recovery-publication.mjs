// Operator recovery is offline: callers obtain authoritative evidence with their
// existing connection, then publish only the original engine's validated output.
// No credentials, market fetches, trades, NAV writes or scheduler changes here.
import {readFile,writeFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {gunzipSync} from 'node:zlib';
import {evaluate,rankInstruments} from './rules.ts';
import {project,envelope,validate} from './project.mjs';
import {validateResearch} from '../shared/research-validator.mjs';
import {coverageFor} from './partial-quotes.mjs';
import {reconcileClose} from './close-agreement.mjs';
import {requirePublishable,verifyMarketInputs} from './publication.mjs';

export function readEnvelope(rows){
  if(!rows?.[1]||rows[0].join(',')!=='batch_id,part,parts,sha256,payload_json')throw Error('Invalid recovery envelope');
  const records=rows.slice(1),[batch,,count,digest]=records[0];
  if(Number(count)!==records.length||records.some((r,i)=>r[0]!==batch||Number(r[1])!==i+1||Number(r[2])!==records.length||r[3]!==digest))throw Error('Mixed recovery envelope');
  const raw=gunzipSync(Buffer.from(records.map(r=>r[4]).join(''),'base64'));
  if(createHash('sha256').update(raw).digest('hex')!==digest)throw Error('Recovery checksum mismatch');
  const snapshot=JSON.parse(raw);validate(snapshot);validateResearch(snapshot);
  return {snapshot,batch,checksum:digest};
}

function noticeTime(row){
  let day=String(row['發言日期']||'').replaceAll('/','').replaceAll('-','');
  if(day.length===7)day=String(Number(day.slice(0,3))+1911)+day.slice(3);
  const time=String(row['發言時間']||'').replaceAll(':','').padStart(6,'0');
  return Date.parse(`${day.slice(0,4)}-${day.slice(4,6)}-${day.slice(6,8)}T${time.slice(0,2)}:${time.slice(2,4)}:${time.slice(4,6)}+08:00`);
}
const financialKeys=['financial_status','latest_period','revenue_growth','quarterly_growth','operating_margin','cfo_margin','revenue_ttm','fundamental_release_key'];
export function verifySavedTwStock(stock,baseline,quote,version,savedVersion,notices,baselineAt,day){
  const fail=reason=>({ok:false,reason});
  if(stock.market!=='TW'||stock.priceDate!==day||stock.marketEvent)return fail('Wrong market/session or market event');
  if(!/Cannot read properties of undefined \(reading 'at'\)|財報來源：來源HTTP 402: api\.finmindtrade\.com/.test(stock.sourceError||''))return fail('Failure requires separate source investigation');
  const p=stock.priceValidation;
  if(p?.cutoff!==day||!Number.isFinite(Date.parse(p.validatedAt))||!['google_cent_precision','source_verified','fallback_verified'].includes(p.mode))return fail('No prior verified target-session price');
  if(quote?.priceDate!==day||quote.currency!=='TWD'||p.googleClose!==quote.close||p.referenceClose!==stock.close)return fail('Price evidence changed');
  try{reconcileClose(stock.close,quote.close);}catch{return fail('Close mismatch');}
  if(stock.history?.at(-1)?.date!==day)return fail('Saved technical history is not current');
  if(!baseline||baseline.financial?.financial_status!=='ok'||stock.financial?.financial_status!=='ok'||financialKeys.some(k=>stock.financial[k]!==baseline.financial[k]))return fail('Financial metrics changed or incomplete');
  if(!version?.token||version.period!==stock.financial.latest_period||version.token!==savedVersion?.token)return fail('Official filing version changed or unknown');
  for(const row of notices){
    const symbol=String(row['公司代號']??row.SecuritiesCompanyCode??'').trim();
    const title=String(row['主旨']??row['主旨 ']??'');
    if(symbol!==stock.symbol||!['財報','財務報告','現金流量','重編'].some(k=>title.includes(k)))continue;
    const at=noticeTime(row);
    if(!Number.isFinite(at)||at>Date.parse(baselineAt))return fail('New or undated financial notice requires verification');
  }
  return {ok:true,priceDate:day,close:stock.close,referenceClose:p.referenceClose,googleClose:quote.close,
    originalValidatedAt:p.validatedAt,financialVersion:version.token,financialReleaseKey:stock.financial.fundamental_release_key};
}

export async function rebuildVerifiedMarket(prior,market,stocks,macro,at){
  if(!['US','TW'].includes(market))throw Error('Explicit single market required');
  const old=prior.markets[market],day=macro.marketAsOf;
  const symbols=new Set(old.stocks.map(s=>s.symbol));
  if(day<old.macro.marketAsOf||stocks.length!==old.stocks.length||new Set(stocks.map(s=>s.symbol)).size!==stocks.length||stocks.some(s=>s.market!==market||!symbols.has(s.symbol)))throw Error('Recovery pool/session mismatch');
  if(stocks.some(s=>(s._financialError||s.financialPending)&&!s.sourceError))throw Error('Pending financial source must remain explicitly unresolved');
  const coverage=coverageFor(stocks,day,old.macro.quoteCoverage?.lastCompleteDate||old.macro.marketAsOf);
  macro={...macro,quoteCoverage:coverage,marketComplete:coverage.retained===0,lastMarketPublishedAt:at};
  const scores=rankInstruments(stocks,macro,day).filter(s=>s.rankScore!==null).sort((a,b)=>b.rankScore-a.rankScore||a.key.localeCompare(b.key));
  const ranks=new Map(scores.map((s,i)=>[s.key,{rank:i+1,score:s.rankScore,detail:s.rankDetail,date:day,archived:false,divergence:evaluate(s,macro,new Date(at)).divergence}]));
  const instruments=stocks.map(s=>({...s,evaluation:evaluate(s,macro,new Date(at)),researchRank:ranks.get(s.key)||null}));
  requirePublishable(verifyMarketInputs(instruments.filter(s=>!s.sourceError),old.stocks));
  const other=market==='TW'?'US':'TW';
  const job={market,status:coverage.retained?'partial':'done',total:stocks.length,updated:coverage.updated,failed:coverage.retained,
    created_at:at,updated_at:at,retained:coverage.retained,fallback:0};
  const baseline=JSON.parse(await readFile(new URL('../data/tracking-baseline.json',import.meta.url)));
  const snapshot=project({authenticated:false,storageReady:true,serverTime:at,jobs:[job,...prior.jobs].slice(0,16),
    instruments:[...instruments,...prior.markets[other].stocks],macros:{[market]:macro,[other]:prior.markets[other].macro},
    strategySignalTimes:{[market]:at,[other]:prior.markets[other].signalAt}},baseline,prior.qa);
  // The other market remains byte-for-byte identical, including its marks.
  snapshot.markets[other]=structuredClone(prior.markets[other]);
  validate(snapshot);validateResearch(snapshot);
  const packed=envelope(snapshot);
  return {snapshot,rows:packed.rows,batch:packed.id,checksum:packed.checksum,coverage};
}

export async function recoverSavedTaiwan(input){
  const current=readEnvelope(input.currentRows),baseline=readEnvelope(input.baselineRows);
  const day=input.quoteBatch?.day,at=input.at||new Date().toISOString();
  if(input.market!=='TW'||input.quoteBatch.market!=='TW'||input.quoteBatch.status!=='REFERENCE_QUOTES_COMPLETE'||day!==current.snapshot.markets.TW.macro.marketAsOf||!baseline.snapshot.markets.TW.macro.marketComplete)throw Error('Complete TW evidence and baseline required');
  if(input.quoteBatch.expected!==current.snapshot.markets.TW.stocks.length||input.quoteBatch.missing?.length)throw Error('Reference pool incomplete');
  const required=['income-listed','income-otc','notices-listed','notices-otc'];
  if(required.some(k=>input.receipts?.[k]?.status!==200||!Number.isFinite(Date.parse(input.receipts[k].at))||Date.parse(input.receipts[k].at)>Date.parse(at)||Date.parse(input.receipts[k].at)<Date.parse(current.snapshot.generatedAt)))throw Error('Official metadata receipt missing or predates failure');
  const evidence=[],stocks=current.snapshot.markets.TW.stocks.map(s=>{
    if(!s.sourceError)return s;
    const b=baseline.snapshot.markets.TW.stocks.find(x=>x.symbol===s.symbol);
    const proof=verifySavedTwStock(s,b,input.quoteBatch.quotes[s.symbol],input.officialVersions[s.symbol],input.savedVersions[s.symbol],input.notices,baseline.snapshot.generatedAt,day);
    evidence.push({symbol:s.symbol,...proof});
    return proof.ok?{...s,integrity:true,sourceError:null,lastAttemptAt:at,sourceWarning:'接手復核原日已驗證行情與未變更財報；未回填歷史申報時點'}:s;
  });
  if(!evidence.some(p=>p.ok))throw Error('No verified recovery progress; retain published batch');
  const result=await rebuildVerifiedMarket(current.snapshot,'TW',stocks,structuredClone(current.snapshot.markets.TW.macro),at);
  return {...result,market:'TW',day,beforeBatch:current.batch,evidence,receipts:input.receipts,
    officialFinancialVersions:Object.fromEntries(evidence.filter(x=>x.ok).map(x=>[x.symbol,input.officialVersions[x.symbol]])),
    untouchedMarket:'US',untouchedMarketHash:createHash('sha256').update(JSON.stringify(current.snapshot.markets.US)).digest('hex')};
}

if(process.argv[1]&&new URL(import.meta.url).pathname===process.argv[1]){
  const result=await recoverSavedTaiwan(JSON.parse(await readFile(process.argv[2])));
  await writeFile(process.argv[3],JSON.stringify(result));
  console.log(JSON.stringify({market:result.market,day:result.day,batch:result.batch,coverage:result.coverage,
    blocked:result.evidence.filter(x=>!x.ok).map(x=>({symbol:x.symbol,reason:x.reason}))}));
}
