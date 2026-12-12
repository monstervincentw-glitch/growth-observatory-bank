import assert from 'node:assert/strict';
import {test} from 'node:test';
import {applyBankShareBasisGate, preSplitCompleteDate, PREFIX} from './split-basis.mjs';

const observed = {key:'US:SITM',symbol:'SITM',priceDate:'2026-12-11',close:147.71,integrity:true,
  sourceError:null,financial:{shares:30209731,shares_date:'2026-11-01'},features:{
    price_sales:6.5338,market_cap_estimate:4462279247},researchRank:{rank:10}};

test('known split removes the unverified valuation, not the verified quote or original fact',()=>{
  const blocked=applyBankShareBasisGate(observed,observed.priceDate);
  assert.equal(blocked.close,observed.close);
  assert.deepEqual(blocked.financial,observed.financial);
  assert.equal(blocked.features.price_sales,null);
  assert.equal(blocked.features.market_cap_estimate,null);
  assert.equal(blocked.researchRank,null);
  assert.equal(blocked.integrity,false);
  assert.ok(blocked.sourceError.startsWith(PREFIX));
  assert.equal(preSplitCompleteDate(blocked),'2026-12-04');
  assert.strictEqual(applyBankShareBasisGate(blocked,'2026-12-11'),blocked);
});
test('a later financial date alone cannot clear the review',()=>{
  const later={...observed,financial:{...observed.financial,shares_date:'2026-12-11'}};
  assert.ok(applyBankShareBasisGate(later,'2026-12-11').sourceError.startsWith(PREFIX));
});
test('the gate leaves other symbols, pre-split observations and independent quote failures alone',()=>{
  for(const s of [{...observed,key:'US:ADI'},{...observed,priceDate:'2026-12-04'},
    {...observed,sourceError:'missing latest close',integrity:false}])
    assert.strictEqual(applyBankShareBasisGate(s,'2026-12-11'),s);
});
