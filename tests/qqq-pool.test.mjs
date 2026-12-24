import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {gunzipSync} from 'node:zlib';
import {refreshPool,eligibleMembers} from '../engine/pool-job.mjs';
import {BASE_US,poolVersion,validateMembership} from '../shared/pool-membership.mjs';
import {validateResearch} from '../shared/research-validator.mjs';
import {validateBars} from '../engine/quality.ts';
import {evaluate} from '../engine/rules.ts';
const ms=86400000;
const stamp=new Date().toISOString();
let session=new Date(Date.now()-ms);while([0,6].includes(session.getUTCDay()))session=new Date(+session-ms);
const day=session.toISOString().slice(0,10),seen=new Date(+session-ms).toISOString();
function fixture(){
 const s=JSON.parse(gunzipSync(readFileSync(new URL('../data/snapshot.json.gz',import.meta.url))));
 s.generatedAt=stamp;
 for(const block of Object.values(s.markets)){
  block.macro.marketAsOf=day;block.macro.lastMarketPublishedAt=stamp;
  Object.assign(block.macro,{status:"vintage_verified",macro_stress:0,legacyStress:0,categoryStates:{rates:0,conditions:0,inflation:0},scoreRange:[0,0],decision:"non_red"});
  for(const x of block.stocks){if(!x.marketEvent){x.priceDate=day;x.priceValidation.cutoff=day;}if(x.researchRank)x.researchRank.date=day;x.evaluation=evaluate(x,block.macro);}
 }
 const member={symbol:'ANT',name:'Synthetic added company',source:'Invesco QQQ',sourceAsOf:day,
  firstSeenAt:seen,eligibleAfter:day,status:'pending',reasons:['尚待驗證']};
 s.markets.US.macro.researchPool={schema:1,policy:'baseline-plus-qqq-v1',version:poolVersion([...BASE_US,'ANT']),members:[member],observationSymbols:[...BASE_US].sort()};
 return s;
}
test('short price history stays invalid for normal strategy acquisition',()=>{
 const bars=[{date:day,open:10,high:11,low:9,close:10,adjClose:10,volume:100}];
 assert.throws(()=>validateBars(bars),/252/);assert.equal(validateBars(bars,1).bars.length,1);
});
test('pending quote/financial data never changes existing stock inputs or creates a signal',async()=>{
 const s=fixture(),before=structuredClone(s.markets.US.stocks),tw=structuredClone(s.markets.TW);let calls=0;
 const result=await refreshPool(s,{benchmark:async()=>[{date:day}],inspect:async()=>{
  calls++;return {summary:{quote:{priceDate:day,close:100,history_sessions:23},financialStatus:'insufficient_quarterly_revenue',reasons:['有效行情少於 252 日']},instrument:null};
 }});
 assert.equal(calls,1);assert.equal(result.snapshot.markets.US.stocks.length,89);
 for(const old of before){const after=result.snapshot.markets.US.stocks.find(s=>s.symbol===old.symbol);
  assert.deepEqual(after.financial,old.financial);assert.equal(after.close,old.close);
 }
 assert.deepEqual(result.snapshot.markets.TW,tw);
 assert.equal(result.snapshot.markets.US.macro.researchPool.members[0].quote.close,100);
 assert.deepEqual(eligibleMembers(result.snapshot.markets.US.macro.researchPool,day),[]);
});
test('a fully verified new member is accepted by both projection and strict research validation',async()=>{
 const s=fixture();const addition={...structuredClone(s.markets.US.stocks[0]),key:'US:ANT',symbol:'ANT',ticker:'ANT',name:'Synthetic added company'};
 const result=await refreshPool(s,{benchmark:async()=>[{date:day}],inspect:async()=>({summary:{reasons:[],financialStatus:'ok'},instrument:addition})});
 assert.equal(result.snapshot.markets.US.stocks.length,90);
 assert.doesNotThrow(()=>validateResearch(result.snapshot));
 const b=result.snapshot.markets.US;
 assert.equal(validateMembership('US',b.stocks,b.macro,result.snapshot.generatedAt),90);
 const bad=structuredClone(result.snapshot);bad.markets.US.stocks.pop();
 assert.throws(()=>validateResearch(bad),/研究池/);
});
test('429 stops the group and leaves untouched members available for a later session',async()=>{
 const s=fixture(),p=s.markets.US.macro.researchPool;
 p.members.push({...p.members[0],symbol:'NEW'});p.version=poolVersion([...BASE_US,'ANT','NEW']);let calls=0;
 const result=await refreshPool(s,{benchmark:async()=>[{date:day}],inspect:async()=>{calls++;throw Error('HTTP 429');}});
 assert.equal(calls,1);assert.equal(result.snapshot.markets.US.stocks.length,89);
 assert.equal(eligibleMembers(result.snapshot.markets.US.macro.researchPool,day).length,1);
});

test('pre-entry session makes zero benchmark, quote or financial requests, including reserved work',async()=>{
 const s=fixture(),m=s.markets.US.macro.researchPool.members[0];
 m.eligibleAfter='2099-01-01';
 const forbidden=async()=>assert.fail('premature provider request');
 assert.deepEqual(eligibleMembers(s.markets.US.macro.researchPool,day),[]);
 assert.deepEqual(await refreshPool(s,{inspect:forbidden,benchmark:forbidden}),{unchanged:true});
 assert.deepEqual(await refreshPool(s,{reservedSymbols:['ANT'],inspect:forbidden,benchmark:forbidden}),{unchanged:true});
});
test('missing or stale QQQ benchmark stops before all constituent requests',async()=>{
 const s=fixture(),old=structuredClone(s),forbidden=async()=>assert.fail('constituent provider request after bad benchmark');
 for(const benchmark of [async()=>{throw Error('HTTP 429');},async()=>[{date:'2006-01-01'}],async()=>[]]){
  const outcome=await refreshPool(s,{inspect:forbidden,benchmark});
  assert.equal(outcome.unchanged,true);assert.match(outcome.reason,/QQQ_BENCHMARK/);assert.deepEqual(s,old);
 }
});
