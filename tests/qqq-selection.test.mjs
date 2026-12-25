import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {gunzipSync} from 'node:zlib';
import {poolVersion,BASE_US,selectionAllowed} from '../shared/pool-membership.mjs';
import {reselect} from '../engine/research-selection.mjs';
import {evaluate,rankInstruments} from '../engine/rules.ts';
import {validateResearch} from '../shared/research-validator.mjs';
const input=()=>JSON.parse(gunzipSync(readFileSync(new URL('../data/snapshot.json.gz',import.meta.url))));
const raw=JSON.parse(readFileSync(new URL('../docs/qqq-holdings-20261222.json',import.meta.url)));
function fixture(){
 const s=input(),at=new Date().toISOString();
 const selected=raw.holdings.filter(r=>['COM','ADR','DRNY'].includes(r.securityTypeCode)).map(r=>r.ticker).sort();
 // A fully closed session in both markets, including before New York midnight.
 const day=new Date(Date.now()-86400000).toISOString().slice(0,10);let d=new Date(day+'T12:00:00Z');while([0,6].includes(d.getUTCDay()))d=new Date(+d-86400000);
 const cutoff=d.toISOString().slice(0,10);
 for(const block of Object.values(s.markets)){
  Object.assign(block.macro,{marketAsOf:cutoff,lastMarketPublishedAt:at,status:"vintage_verified",macro_stress:0,legacyStress:0,categoryStates:{rates:0,conditions:0,inflation:0},scoreRange:[0,0],decision:"non_red"});
  for(const i of block.stocks){if(!i.marketEvent){i.priceDate=cutoff;i.priceValidation.cutoff=cutoff;}if(i.researchRank)i.researchRank.date=cutoff;i.evaluation=evaluate(i,block.macro);}
 }
 s.generatedAt=at;
 const seen=new Date(Date.parse(cutoff)-3*86400000).toISOString();
 const members=selected.filter(x=>!BASE_US.includes(x)).map(symbol=>({symbol,name:symbol,source:'Invesco QQQ',sourceAsOf:cutoff,firstSeenAt:seen,eligibleAfter:cutoff}));
 const pool={schema:1,policy:'baseline-plus-qqq-v1',version:poolVersion([...BASE_US,...members.map(m=>m.symbol)]),members,observationSymbols:[...BASE_US].sort(),
  latestQQQSymbols:selected,sourceAsOf:cutoff,sourceHash:'a'.repeat(64),selectionPolicy:'qqq-current-v1',universeVersion:poolVersion(selected),selectionConfiguredAt:at};
 s.markets.US.macro.researchPool=pool;
 return s;
}
test('all percentiles and signals use QQQ only; financial inputs, marks and TW are untouched',()=>{
 const before=fixture(),after=reselect(before),b=after.markets.US;
 assert.deepEqual(after.markets.TW,before.markets.TW);assert.deepEqual(b.marks,before.markets.US.marks);
 const selected=new Set(b.macro.researchPool.latestQQQSymbols);
 const expected=rankInstruments(before.markets.US.stocks.filter(s=>selected.has(s.symbol)),b.macro,b.macro.marketAsOf).filter(s=>s.rankScore!==null);
 assert.equal(b.stocks.filter(s=>s.researchRank).length,expected.length);
 for(const [n,i] of b.stocks.entries()){
  const prior=before.markets.US.stocks[n];
  for(const key of Object.keys(prior).filter(k=>!['evaluation','researchRank'].includes(k)))assert.deepEqual(i[key],prior[key],i.symbol+':'+key);
  if(!selected.has(i.symbol)){assert.equal(i.researchRank,null);assert.equal(i.evaluation.primary,false);assert.equal(i.evaluation.buy_hold,false);assert.equal(i.evaluation.fundamental,prior.evaluation.fundamental);}
  else if(i.researchRank)assert.equal(i.researchRank.score,expected.find(e=>e.symbol===i.symbol).rankScore);
 }
 assert.doesNotThrow(()=>validateResearch(after));
 const outside=b.stocks.find(s=>!selected.has(s.symbol)&&s.evaluation.fundamental&&s.evaluation.tradable&&s.evaluation.fresh);
 const corrupt=structuredClone(after);corrupt.markets.US.stocks.find(s=>s.symbol===outside.symbol).evaluation.primary=true;
 assert.throws(()=>validateResearch(corrupt),/策略旗標/);
});
test('removed members are denied entry immediately while retained for exit review',()=>{
 const s=fixture(),pool=s.markets.US.macro.researchPool;
 const chosen=s.markets.US.stocks.find(x=>pool.latestQQQSymbols.includes(x.symbol)&&x.researchRank);
 pool.latestQQQSymbols=pool.latestQQQSymbols.filter(x=>x!==chosen.symbol);pool.universeVersion=poolVersion(pool.latestQQQSymbols);
 const result=reselect(s),held=result.markets.US.stocks.find(x=>x.symbol===chosen.symbol);
 assert.ok(held);assert.equal(held.researchRank,null);assert.equal(held.evaluation.primary,false);
 assert.deepEqual(held.financial,chosen.financial);assert.deepEqual(held.history,chosen.history);
});
test('stale, future or unknown membership never silently broadens the pool',()=>{
 const s=fixture(),i=s.markets.US.stocks.find(x=>s.markets.US.macro.researchPool.latestQQQSymbols.includes(x.symbol)),m=s.markets.US.macro;
 for(const bad of [{sourceAsOf:'2006-01-01'},{sourceAsOf:'2099-01-01'},{selectionPolicy:'unknown'}]){
  const macro=structuredClone(m);Object.assign(macro.researchPool,bad);assert.equal(selectionAllowed(i,macro),false);
 }
});
