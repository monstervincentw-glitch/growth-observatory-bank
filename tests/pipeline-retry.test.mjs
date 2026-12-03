import test from 'node:test';
import assert from 'node:assert/strict';
import {refreshInstrument} from '../engine/providers.ts';
import {reconcilePipelineClose,calculate} from '../engine/pipeline-job.mjs';
import {sameCloseReusable} from '../engine/quality.ts';

const day='2026-12-03';
const old={market:'TW',symbol:'2330',ticker:'2330.TW',benchmark:'0052',priceDate:day,close:100,
  integrity:true,financialObservedAt:'2026-12-02T09:00:00Z',
  financial:{financial_status:'ok',latest_period:'2026-09-30'},
  history:[{date:day,close:98}],features:{saved:true}};
const context={market:'TW',cutoff:day,benchmarks:{}};
const quote={priceDate:day,currency:'TWD',close:100};

test('actual same-close provider and daily adapter reuse history without bars or network',async()=>{
  const original=globalThis.fetch;let requests=0;
  globalThis.fetch=async()=>{requests++;throw Error('same close must not fetch');};
  try{
    const result=await refreshInstrument(structuredClone(old),context,true);
    assert.equal(result._bars,undefined); // The actual provider contract that previously crashed.
    reconcilePipelineClose(result,quote,context);
    assert.equal(requests,0);
    assert.deepEqual(result.history,old.history);
    assert.deepEqual(result.features,old.features);
    assert.equal(result.financialObservedAt,old.financialObservedAt);
  }finally{globalThis.fetch=original;}
});
test('same-close reuse still rejects wrong dates, currencies and mismatching prices',()=>{
  for(const q of [{...quote,close:101},{...quote,priceDate:'2026-12-02'},{...quote,currency:'USD'}]){
    assert.throws(()=>reconcilePipelineClose({...old,priceValidation:{mode:'same_close_snapshot'}},q,context));
  }
  assert.throws(()=>reconcilePipelineClose({...old,priceValidation:{}},quote,context),/已驗證歷史行情/);
  assert.equal(sameCloseReusable({...old,integrity:false},day),false);
});
test('a changed same-day Taiwan filing is fetched while its validated quote uses cached bars',async()=>{
  const start=Date.parse(day+'T00:00:00Z')-319*86400000;
  const bars=Array.from({length:320},(_,i)=>({date:new Date(start+i*86400000).toISOString().slice(0,10),
    time:start+i*86400000,open:100,close:100,high:101,low:99,adjClose:100,adjOpen:100,volume:1e6}));
  const original=globalThis.fetch;const urls=[];
  globalThis.fetch=async url=>{urls.push(String(url));return new Response('{}',{status:503});};
  try{
    await assert.rejects(refreshInstrument(structuredClone(old),{...context,benchmarks:{'0052':bars}},false,bars),/財報來源/);
    assert.equal(urls.length,2);
    assert.ok(urls.every(u=>u.includes('api.finmindtrade.com')&&u.includes('Statement')));
    assert.ok(!urls.some(u=>u.includes('yahoo')||u.includes('TaiwanStockPrice')));
  }finally{globalThis.fetch=original;}
});
test('zero successful updates preserve the published ranking and all prior symbol checkpoints',async()=>{
  const previous={...old,researchRank:{rank:1}};
  const input={market:'TW',batch:{market:'TW',status:'REFERENCE_QUOTES_COMPLETE',day,expected:1,
    quotes:{'2330':quote},inactive:[],missing:[]},prior:{snapshot:{markets:{TW:{stocks:[previous],
      macro:{marketAsOf:'2026-12-02',marketComplete:true}}}}},
    runtime:{bars:{'2330':[{close:100}]},financialVersions:{'2330':{period:'2026-09-30',token:'verified'}}},
    financialVersions:{'2330':{period:'2026-09-30',token:'unconfirmed-new'}}};
  const before=structuredClone(input);
  const result=await calculate(input,()=>{},{
    yahoo:async()=>[{date:day}],refreshMacro:async()=>({}),
    refreshInstrument:async()=>{throw Error('source quota');}});
  assert.equal(result.noProgress,true);
  assert.equal(result.coverage.updated,0);assert.equal(result.coverage.retained,1);
  assert.equal(result.coverage.lastCompleteDate,'2026-12-02');
  assert.deepEqual(result.runtime.financialVersions,input.runtime.financialVersions);
  assert.deepEqual(result.runtime.bars,input.runtime.bars);
  assert.equal(result.rows,undefined);
  assert.deepEqual(input,before);
});
