import test from 'node:test';
import assert from 'node:assert/strict';
import {refreshIsolated,coverageFor,validCoverage} from '../engine/partial-quotes.mjs';
import {evaluate} from '../engine/rules.ts';
test('one failed symbol retains its own price and does not cancel its neighbor',async()=>{
  const old={symbol:'BAD',priceDate:'2026-12-01',close:10,financial:{unchanged:true}};
  const [bad,good]=await Promise.all([
    refreshIsolated(old,async()=>{throw Error('missing quote')},'2026-12-03T01:00:00Z',[{close:10}]),
    refreshIsolated({...old,symbol:'GOOD'},async()=>({symbol:'GOOD',priceDate:'2026-12-02',close:11}), '2026-12-03T01:00:00Z')]);
  assert.equal(bad.close,10);assert.equal(bad.priceDate,'2026-12-01');assert.equal(bad.integrity,false);
  assert.equal(bad.sourceError,'missing quote');assert.deepEqual(bad.financial,old.financial);
  assert.equal(good.priceDate,'2026-12-02');assert.equal(good.close,11);
});
test('partial coverage accounts for inactive and retained symbols without claiming completion',()=>{
  const good={symbol:'GOOD'};
  const bad={symbol:'BAD',priceDate:'2026-12-01',integrity:false,sourceError:'missing',researchRank:null,
    evaluation:{fresh:false,primary:false,buy_hold:false}};
  const rows=[good,bad,{symbol:'INACTIVE',marketEvent:{}}];
  const coverage=coverageFor(rows,'2026-12-02','2026-12-01');
  const macro={marketAsOf:'2026-12-02',marketComplete:false,quoteCoverage:coverage};
  assert.deepEqual([coverage.updated,coverage.retained,coverage.inactive],[1,1,1]);
  assert.equal(coverage.lastCompleteDate,'2026-12-01');assert.equal(validCoverage(macro,rows),true);
  assert.equal(validCoverage({...macro,quoteCoverage:{...coverage,retained:0}},rows),false);
  assert.equal(validCoverage(macro,[good,{...bad,evaluation:{fresh:true}},rows[2]]),false);
});
