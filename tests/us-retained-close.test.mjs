import {test} from 'node:test';
import assert from 'node:assert/strict';
import {confirmRetainedUSClose,staleRetainedUSQuote} from '../engine/us-retained-close.mjs';
const prior='2026-12-22',day='2026-12-23';
const stock={market:'US',symbol:'ETSY',priceDate:prior,close:74.91999816894531,
 priceValidation:{cutoff:prior},integrity:false,sourceError:'Current quote not yet verified'};
const macro={marketAsOf:day,marketComplete:false,quoteCoverage:{status:'PARTIAL',affected:['ETSY']}};
const bars=[{date:prior,close:74.91999816894531,adjClose:74.91999816894531},
 {date:day,open:75.37000274658203,high:75.37000274658203,low:73.48999786376953,
 close:74.41000366210938,adjClose:74.41000366210938,volume:1584700}];
const raw=[{stock_id:'ETSY',date:prior,Open:74.24,High:76.07,Low:74.16,Close:74.92,Adj_Close:74.92,Volume:2144000},
 {stock_id:'ETSY',date:day,Open:75.37,High:75.37,Low:73.49,Close:74.41,Adj_Close:74.41,Volume:1584700}];
const run=(b=bars,s=stock,r=raw,m=macro)=>confirmRetainedUSClose(b,s,r,day,m);
test('real retained 12/22 close corroborates only 12/22; independent sources confirm 12/23',()=>{
 const before=JSON.stringify({bars,stock,raw,macro});const r=run();assert.equal(r.bars,bars);
 assert.equal(r.audit.date,day);assert.equal(r.audit.retainedPriceDate,prior);
 assert.equal(r.audit.primaryClose,74.41000366210938);assert.equal(r.audit.publishedSnapshotChanged,false);
 assert.equal(JSON.stringify({bars,stock,raw,macro}),before);
});
test('same-session source disagreement still blocks',()=>assert.throws(()=>run(bars,stock,[raw[0],{...raw[1],Close:73}])));
test('missing primary or secondary current bar cannot be filled with the prior close',()=>{
 assert.throws(()=>run(bars.slice(0,1)));assert.throws(()=>run(bars,stock,raw.slice(0,1)));
});
test('wrong symbol, duplicate or future source date blocks',()=>{
 for(const r of [[raw[0],{...raw[1],stock_id:'OTHER'}],[...raw,raw[1]],[raw[0],{...raw[1],date:'2026-12-24'}]])assert.throws(()=>run(bars,stock,r));
});
test('unverified or unmarked retained row cannot invoke recovery',()=>{
 assert.equal(staleRetainedUSQuote({...stock,priceDate:day},macro,day),false);
 assert.throws(()=>run(bars,stock,raw,{...macro,marketComplete:true}));
 assert.throws(()=>run(bars,{...stock,priceValidation:{cutoff:day}}));
 assert.throws(()=>run(bars,{...stock,market:'TW'}));
});
test('missing or conflicting overlap and changed adjustment basis stay blocked',()=>{
 assert.throws(()=>run(bars,stock,raw.slice(1)));assert.throws(()=>run(bars,{...stock,close:80}));
 assert.throws(()=>run(bars,stock,[raw[0],{...raw[1],Adj_Close:60}]));
});
test('invalid OHLC and volume stay blocked',()=>{
 for(const patch of [{High:70},{Volume:0},{Adj_Close:NaN},{Open:-1}])assert.throws(()=>run(bars,stock,[raw[0],{...raw[1],...patch}]));
});
