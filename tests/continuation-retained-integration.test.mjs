import {test} from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,mkdir,writeFile,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {execFileSync} from 'node:child_process';
const script=new URL('../engine/continuation-quotes.mjs',import.meta.url).pathname;
async function fixture(sameSession,bounded=false,stockCount=1,responseStatus=200){
 const root=await mkdtemp(join(tmpdir(),'retained-us-'));
 for(const dir of ['weekly-vintages','etf-inputs','financial-versions'])await mkdir(join(root,dir));
 const day='2026-12-23',prior='2026-12-22';
 const stock={market:'US',symbol:'ETSY',ticker:'ETSY',priceDate:sameSession?day:prior,close:74.92,
  integrity:!sameSession?false:true,sourceError:sameSession?null:'Retained source unavailable',priceValidation:{cutoff:sameSession?day:prior},financial:{}};
 const snapshot={generatedAt:'2026-12-24T01:00:00Z',markets:{US:{macro:{marketAsOf:day,marketComplete:sameSession,
  quoteCoverage:{status:sameSession?'COMPLETE':'PARTIAL',affected:sameSession?[]:['ETSY']}},stocks:[stock]}}};
 if(stockCount>1)snapshot.markets.US.stocks=Array.from({length:stockCount},(_,i)=>({...stock,symbol:'S'+i,ticker:'S'+i,close:74.41000366210938}));
 const source=JSON.stringify(snapshot);await writeFile(join(root,'snapshot.json'),source);
 await writeFile(join(root,'financial-versions/US.json'),'{}');
 await writeFile(join(root,'etf-inputs/'+day+'.json'),'{"status":"VERIFIED"}');
 await writeFile(join(root,'runtime.json'),JSON.stringify({US:{bars:{},benchmarks:Object.fromEntries(['QQQ','SOXX','IGV'].map(s=>[s,[{date:day}]]))}}));
 // Deliberately synthetic long lookback; only the last two sessions use the
 // independently saved public-source values from this regression case.
 const stamps=Array.from({length:253},(_,i)=>Date.parse(day+'T15:00:00Z')/1000-(252-i)*86400);
 const q={open:stamps.map(()=>74.92),high:stamps.map(()=>76.07),low:stamps.map(()=>74.16),close:stamps.map(()=>74.92),volume:stamps.map(()=>2144000)};
 q.open[252]=75.37000274658203;q.high[252]=75.37000274658203;q.low[252]=73.48999786376953;q.close[252]=74.41000366210938;q.volume[252]=1584700;
 const yahoo={chart:{result:[{timestamp:stamps,indicators:{quote:[q],adjclose:[{adjclose:q.close}]}}]}};
 const finmind={status:200,data:[{date:prior,stock_id:'ETSY',Open:74.24,High:76.07,Low:74.16,Close:74.92,Adj_Close:74.92,Volume:2144000},
  {date:day,stock_id:'ETSY',Open:75.37,High:75.37,Low:73.49,Close:74.41,Adj_Close:74.41,Volume:1584700}]};
 await writeFile(join(root,'fixtures.json'),JSON.stringify({yahoo,finmind}));
 const wrapper=join(root,'offline-fetch.mjs');await writeFile(wrapper,`import {readFileSync} from 'node:fs';
const fixtures=JSON.parse(readFileSync(${JSON.stringify(join(root,'fixtures.json'))}));
let count=0;globalThis.fetch=async address=>{if(++count>${stockCount>1?8:2})throw Error('Unexpected repeated source request');const host=new URL(String(address)).hostname;
if(host==='query1.finance.yahoo.com')return new Response(JSON.stringify(fixtures.yahoo),{status:${responseStatus}});
if(host==='api.finmindtrade.com')return new Response(JSON.stringify(fixtures.finmind));throw Error('Unmocked source forbidden');};`);
 try{
  const command=bounded?new URL('../engine/run-us-continuation-recovery.mjs',import.meta.url).pathname:script;
  execFileSync(process.execPath,['--import',wrapper,command,join(root,'snapshot.json'),root,join(root,'runtime.json'),'["US"]'],{stdio:'pipe',env:{...process.env,US_RECOVERY_PHASE:'1'}});
  assert.equal(await readFile(join(root,'snapshot.json'),'utf8'),source);
  const first=JSON.parse(await readFile(join(root,'continuation-quotes.json'),'utf8'));
  if(!bounded)return first;
  execFileSync(process.execPath,['--import',wrapper,command,join(root,'snapshot.json'),root,join(root,'continuation-runtime.json.gz'),'["US"]'],{stdio:'pipe',env:{...process.env,US_RECOVERY_PHASE:'2'}});
  return {first,second:JSON.parse(await readFile(join(root,'continuation-quotes.json'),'utf8')),ledger:JSON.parse(await readFile(join(root,'us-continuation-recovery/request-log.json'),'utf8'))};
 }finally{await rm(root,{recursive:true,force:true});}
}
test('the complete continuation command recovers an earlier retained date without changing the snapshot',async()=>{
 const r=await fixture(false);assert.deepEqual(r.errors,{});assert.equal(r.bars.US.ETSY.at(-1).date,'2026-12-23');
 assert.equal(r.quoteEvidence.ETSY.mode,'retained_prior_session_two_source_current_close');
});
test('the complete command still rejects a genuine same-date published-price disagreement',async()=>{
 const r=await fixture(true);assert.match(r.errors.US,/Published price mismatch US:ETSY/);
});
test('each phase enforces eight source requests and later phases reuse saved responses',async()=>{
 const r=await fixture(true,true,9);assert.match(r.first.errors.US,/US_RECOVERY_BATCH_BUDGET/);
 assert.equal(r.ledger.phases[0].networkRequests,8);assert.equal(r.ledger.requests.length,9);
 assert.equal(r.ledger.phases[1].networkRequests,1);assert.deepEqual(r.second.errors,{});
 assert.ok(r.ledger.requests.every(x=>x.status==='SUCCESS'));assert.equal(Object.keys(r.second.bars.US).length,9);
});
test('a rejected source is recorded and not retried in a later phase',async()=>{
 const r=await fixture(true,true,1,403);assert.equal(r.ledger.requests.length,1);
 assert.equal(r.ledger.requests[0].status,'FAILED');assert.equal(r.ledger.phases[1].networkRequests,0);
 assert.match(r.second.errors.US,/PREVIOUS_ATTEMPT_NOT_RETRIED/);
});
