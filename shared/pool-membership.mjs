import {createHash} from 'node:crypto';
import contract from './research-contract.json' with {type:'json'};
export const BASE_US=contract.baselineSymbols.US;
export const poolVersion=symbols=>createHash('sha256').update(JSON.stringify([...symbols].sort())).digest('hex').slice(0,16);
export function validateMembership(market,stocks,macro,generated){
 const symbols=stocks.map(s=>s.symbol),pool=macro.researchPool;
 const fail=()=>{throw Error('研究池版本或完整名單不符');};
 if(new Set(symbols).size!==symbols.length)fail();
 if(market!=='US'||!pool){if(symbols.length!==contract.counts[market])fail();return symbols.length;}
 const extra=pool.members?.map(m=>m.symbol)||[],all=[...BASE_US,...extra];
 if(pool.schema!==1||pool.policy!=='baseline-plus-qqq-v1'||new Set(all).size!==all.length||all.length>1000||
    pool.version!==poolVersion(all)||!BASE_US.every(s=>symbols.includes(s))||!symbols.every(s=>all.includes(s))||
    JSON.stringify(pool.observationSymbols)!==JSON.stringify([...symbols].sort()))fail();
 for(const m of pool.members){
  const seen=Date.parse(m.firstSeenAt),at=Date.parse(generated);
  const day=new Intl.DateTimeFormat('en-CA',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(seen));
  if(!m.name||!m.sourceAsOf||m.source!=='Invesco QQQ'||!Number.isFinite(seen)||seen>at||m.eligibleAfter<=day||
    (symbols.includes(m.symbol)&&macro.marketAsOf<m.eligibleAfter))fail();
 }
 if(pool.selectionPolicy){
  const selected=pool.latestQQQSymbols;
  if(pool.selectionPolicy!==SELECTION_POLICY||!Array.isArray(selected)||selected.length<95||selected.length>120||
     new Set(selected).size!==selected.length||!selected.every(s=>all.includes(s))||
     pool.universeVersion!==poolVersion(selected)||!pool.selectionConfiguredAt||!pool.sourceHash)fail();
 }
 return symbols.length;
}

export const SELECTION_POLICY='qqq-current-v1';
export function selectionAllowed(instrument,macro){
 const pool=macro?.researchPool;
 if(instrument.market!=='US'||!pool?.selectionPolicy)return true; // archived pre-migration batches
 if(pool.selectionPolicy!==SELECTION_POLICY||!Array.isArray(pool.latestQQQSymbols))return false;
 const source=pool.sourceAsOf,cutoff=macro.marketAsOf;
 if(!source||!cutoff||source>cutoff||(Date.parse(cutoff)-Date.parse(source))/86400000>7)return false;
 const member=pool.members?.find(m=>m.symbol===instrument.symbol);
 return pool.latestQQQSymbols.includes(instrument.symbol)&&(!member||cutoff>=member.eligibleAfter);
}
