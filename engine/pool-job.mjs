import {installSourceCache} from './source-cache.mjs';
installSourceCache();
import {readFile,writeFile} from 'node:fs/promises';
import {inspectPoolMember} from './providers.ts';
import {poolBenchmark} from './pool-benchmark.mjs';
import {evaluate,rankInstruments} from './rules.ts';
import {BASE_US} from '../shared/pool-membership.mjs';
import {validateResearch} from '../shared/research-validator.mjs';
import {coverageFor} from './partial-quotes.mjs';
import {project,envelope} from './project.mjs';

export function collectibleMember(member,pool,day){
 if(typeof member.eligibleAfter!=='string'||member.eligibleAfter>day)return false;
 if(!pool.selectionPolicy)return true; // Preserve archived registry readability.
 const source=pool.sourceAsOf;
 return pool.selectionPolicy==='qqq-current-v1'&&!!source&&source<=day&&
  (Date.parse(day)-Date.parse(source))/86400000<=7&&pool.latestQQQSymbols?.includes(member.symbol);
}
export function eligibleMembers(pool,day,limit=8){
 return pool.members.filter(m=>m.lastAttemptDay!==day&&collectibleMember(m,pool,day))
  .sort((a,b)=>(a.symbol==='ANT'?-1:b.symbol==='ANT'?1:0)||
    (a.inspectedAt||'').localeCompare(b.inspectedAt||'')||(b.weight||0)-(a.weight||0)||a.symbol.localeCompare(b.symbol))
  .slice(0,limit);
}
export async function refreshPool(snapshot,{inspect=inspectPoolMember,benchmark=poolBenchmark,clock=()=>new Date().toISOString(),limit=8,reservedSymbols}={}){
 const before=snapshot.markets.US,pool=before.macro.researchPool;
 if(!pool)return {unchanged:true};
 const day=before.macro.marketAsOf,work=reservedSymbols?pool.members.filter(m=>reservedSymbols.includes(m.symbol)&&collectibleMember(m,pool,day)).slice(0,8):eligibleMembers(pool,day,limit);
 if(!work.length)return {unchanged:true};
 const next=structuredClone(snapshot),block=next.markets.US,p=block.macro.researchPool;
 const observations=new Map(block.stocks.map(s=>[s.symbol,s]));
 let reference=[];
 try{reference=await benchmark('QQQ','US',day);}catch(error){return {unchanged:true,reason:'QQQ_BENCHMARK_UNAVAILABLE',error:String(error.message||error).slice(0,200)};}
 if(reference.at(-1)?.date!==day)return {unchanged:true,reason:'QQQ_BENCHMARK_DATE_NOT_READY'};
 const benchmarks={QQQ:reference};
 const context={market:'US',cutoff:day,benchmarks,macro:block.macro,createdAt:clock()};
 let collected=0;
 for(const job of work){
  const member=p.members.find(m=>m.symbol===job.symbol);
  const sameCompany=block.stocks.find(s=>s.cik===member.cik&&BASE_US.includes(s.symbol));
  if(sameCompany)member.industry=sameCompany.industry;
  member.lastAttemptDay=day;member.inspectedAt=clock();
  try{
   const {summary,instrument}=await inspect(member,context);
   Object.assign(member,summary,{status:instrument?'observed':'pending'});
   if(instrument)observations.set(member.symbol,instrument);
   collected++;
  }catch(error){
   member.status='pending';member.reasons=['資料來源待確認：'+String(error.message||error).slice(0,180)];
   if(error.poolQuote)member.quote=error.poolQuote;
   // Stop the provider batch on throttling; untouched members keep their budget.
   if(/429|403|限流|cooldown/i.test(String(error.message)))break;
  }
 }
 const stocks=[...observations.values()];
 p.observationSymbols=stocks.map(s=>s.symbol).sort();
 const at=clock(),macro={...block.macro,lastMarketPublishedAt:at};
 macro.quoteCoverage=coverageFor(stocks,day,macro.quoteCoverage?.lastCompleteDate||day);
 macro.marketComplete=macro.quoteCoverage.retained===0;
 const ranked=rankInstruments(stocks,macro,day).filter(s=>s.rankScore!==null)
  .sort((a,b)=>b.rankScore-a.rankScore||a.key.localeCompare(b.key));
 const ranks=new Map(ranked.map((s,i)=>[s.key,{rank:i+1,score:s.rankScore,detail:s.rankDetail,date:day,archived:false,divergence:evaluate(s,macro).divergence}]));
 const instruments=stocks.map(s=>({...s,evaluation:evaluate(s,macro),researchRank:ranks.get(s.key)||null}));
 const dashboard={authenticated:false,storageReady:true,serverTime:at,jobs:next.jobs,
  instruments:[...instruments,...next.markets.TW.stocks],macros:{US:macro,TW:next.markets.TW.macro},
  strategySignalTimes:{US:at,TW:next.markets.TW.signalAt}};
 const baseline=JSON.parse(await readFile(new URL('../data/tracking-baseline.json',import.meta.url)));
 const result=project(dashboard,baseline,next.qa);
 result.markets.TW=next.markets.TW;
 validateResearch(result);
 const packed=envelope(result);
 return {schema:1,snapshot:result,rows:packed.rows,batch:packed.id,checksum:packed.checksum,
  collected,pending:p.members.filter(m=>!observations.has(m.symbol)).length,generatedAt:at};
}
if(process.argv[1]&&new URL(import.meta.url).pathname===process.argv[1]){
 const [input,output]=process.argv.slice(2);
 const value=JSON.parse(await readFile(input));
 await writeFile(output,JSON.stringify(await refreshPool(value.snapshot||value,{reservedSymbols:value.reservedSymbols}))+'\n');
}
