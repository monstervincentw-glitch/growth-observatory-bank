import test from 'node:test';
import assert from 'node:assert/strict';
import {confirmTaiwanBar,twseQuotes} from '../engine/tw-official-close.mjs';

const day='2026-12-22';
const prior=[['2026-12-17',419.5],['2026-12-18',412],['2026-12-21',424.5]];
const bars=[...prior.map(([date,close])=>({date,open:close,close,adjClose:close*.9,adjOpen:close*.9,volume:100})),
  {date:day,open:424,close:417.06195068359375,adjClose:375.3557556152344,adjOpen:381.6,volume:100}];
const stock={market:'TW',symbol:'5434',integrity:true,priceDate:day,close:418,
  priceValidation:{cutoff:day,referenceClose:418},observedAt:'2026-12-22T10:32:21Z',
  history:[...prior.map(([date,close])=>({date,close})),{date:day,close:418}]};
const official={quote:{date:day,open:425,high:429,low:418,close:418,volume:508919},
  source:'TWSE MI_INDEX',sourceUrl:'https://www.twse.com.tw/exchangeReport/MI_INDEX',observedAt:'2026-12-23T02:00:00Z'};

test('official OHLC resolves 5434 while retaining the prior adjusted-price basis',()=>{
  const original=structuredClone(bars);
  const result=confirmTaiwanBar(bars,stock,official,day);
  assert.deepEqual(bars,original);
  assert.deepEqual(result.bars.slice(0,-1),original.slice(0,-1));
  const bar=result.bars.at(-1);
  assert.equal(bar.close,418);assert.equal(bar.open,425);assert.equal(bar.volume,508919);
  assert.ok(Math.abs(bar.adjClose-418*.9)<1e-10);
  assert.ok(Math.abs(bar.adjOpen-425*.9)<1e-10);
  assert.equal(result.audit.providerClose,417.06195068359375);
  assert.equal(result.audit.officialClose,418);
});

test('wrong date, unconfirmed close and missing adjusted overlap remain blocked',()=>{
  for(const change of [{quote:{...official.quote,date:'2026-12-21'}},{quote:{...official.quote,close:419}}])
    assert.throws(()=>confirmTaiwanBar(bars,stock,{...official,...change},day));
  for(const changed of [{...stock,history:stock.history.slice(-2)},
      {...stock,priceValidation:{cutoff:day,referenceClose:NaN}},
      {...stock,history:stock.history.map((p,i)=>i===0?{...p,close:p.close+1}:p)}])
    assert.throws(()=>confirmTaiwanBar(bars,changed,official,day));
});

test('one new official session appends to a saved series without another provider request',()=>{
  const saved=bars.slice(0,-1),original=structuredClone(saved);
  const result=confirmTaiwanBar(saved,stock,official,day);
  assert.deepEqual(saved,original);assert.deepEqual(result.bars.slice(0,-1),original);
  assert.equal(result.bars.at(-1).date,day);assert.equal(result.bars.at(-1).close,418);
  assert.equal(result.audit.providerClose,null);
  const missing={...stock,history:[...stock.history.slice(0,-1),{date:'2026-12-22',close:418},{date:'2026-12-23',close:419}],priceDate:'2026-12-23',close:419,
    priceValidation:{cutoff:'2026-12-23',referenceClose:419}};
  assert.throws(()=>confirmTaiwanBar(saved,missing,{...official,quote:{...official.quote,date:'2026-12-23',close:419}},'2026-12-23'),/skip/);
});

test('TWSE daily report identity, column names and numeric precision are checked',()=>{
  const report={stat:'OK',date:'20261222',tables:[{fields:['證券代號','開盤價','最高價','最低價','收盤價','成交股數'],
    data:[['5434','425.00','429.00','418.00','418.00','508,919']]}]};
  assert.deepEqual(twseQuotes(report,day)['5434'],official.quote);
  assert.throws(()=>twseQuotes({...report,date:'20261221'},day));
  assert.throws(()=>twseQuotes({...report,stat:'無資料'},day));
});
