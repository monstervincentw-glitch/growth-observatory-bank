import test from 'node:test';
import assert from 'node:assert/strict';
import {refreshInstrument,finmind} from '../engine/providers.ts';

const day='2026-12-03',start=Date.parse(day+'T00:00:00Z')-319*86400000;
const bars=Array.from({length:320},(_,i)=>({date:new Date(start+i*86400000).toISOString().slice(0,10),
  time:start+i*86400000,open:100,close:100,high:101,low:99,adjClose:100,adjOpen:100,volume:1e6}));
const stock={market:'TW',symbol:'2330',ticker:'2330.TW',benchmark:'0052',priceDate:day,close:100,
  integrity:true,financialObservedAt:'2026-12-02T09:00:00Z',financial:{latest_period:'2026-09-30',financial_status:'ok'}};
const context={market:'TW',cutoff:day,benchmarks:{'0052':bars}};

test('unchanged same-close Taiwan snapshot makes no source request',async()=>{
  const original=globalThis.fetch;let calls=0;
  globalThis.fetch=async()=>{calls++;throw Error('unexpected source request');};
  try{
    const result=await refreshInstrument(stock,context,true,bars);
    assert.equal(calls,0);assert.equal(result.financialObservedAt,stock.financialObservedAt);
  }finally{globalThis.fetch=original;}
});
test('changed Taiwan financial version is not skipped because its quote is current',async()=>{
  const original=globalThis.fetch,urls=[];
  globalThis.fetch=async url=>{urls.push(String(url));return new Response('{}',{status:503});};
  try{
    await assert.rejects(refreshInstrument(stock,context,false,bars),/財報來源/);
    assert.equal(urls.length,2);assert.ok(urls.every(u=>u.includes('Statement')));
  }finally{globalThis.fetch=original;}
});
test('HTTP 402 opens the FinMind host circuit before another instrument request',async()=>{
  const original=globalThis.fetch;let calls=0;
  globalThis.fetch=async()=>{calls++;return new Response('{}',{status:402,headers:{'Retry-After':'7200'}});};
  try{
    await assert.rejects(finmind('TaiwanStockFinancialStatements','2330'),/402/);
    await assert.rejects(finmind('TaiwanStockFinancialStatements','2344'),/冷卻中/);
    assert.equal(calls,1);
  }finally{globalThis.fetch=original;}
});

test('verified same-close US live financials reuse the completed observation without reacquiring sources',async()=>{
 const original=globalThis.fetch;let calls=0;
 globalThis.fetch=async()=>{calls++;throw Error('unnecessary repeated source request');};
 try{
  const us={...stock,market:'US',symbol:'AAPL',ticker:'AAPL',benchmark:'QQQ',financial:{...stock.financial,date_basis:'LIVE_OBSERVED_SEC'}};
  const result=await refreshInstrument(us,{market:'US',cutoff:day,benchmarks:{QQQ:bars},liveFinancial:true});
  assert.equal(calls,0);assert.equal(result.close,us.close);assert.equal(result.financialObservedAt,us.financialObservedAt);
 }finally{globalThis.fetch=original;}
});
