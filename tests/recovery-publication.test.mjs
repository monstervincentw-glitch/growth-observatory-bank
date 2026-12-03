import test from 'node:test';
import assert from 'node:assert/strict';
import {verifySavedTwStock,rebuildVerifiedMarket} from '../engine/recovery-publication.mjs';
const day='2026-12-03',baselineAt='2026-12-02T09:31:57Z';
const financial={financial_status:'ok',latest_period:'2026-09-30',revenue_growth:.3,quarterly_growth:.4,
  operating_margin:.2,cfo_margin:.3,revenue_ttm:1e9,fundamental_release_key:'verified-q3'};
const stock={market:'TW',symbol:'2330',priceDate:day,close:100,sourceError:"Cannot read properties of undefined (reading 'at')",
  financial,priceValidation:{cutoff:day,mode:'google_cent_precision',validatedAt:'2026-12-03T09:00:00Z',referenceClose:100,googleClose:100},history:[{date:day,close:100}]};
const quote={priceDate:day,currency:'TWD',close:100},version={period:'2026-09-30',token:'unchanged-official'};
const verify=(s=stock,v=version,notices=[])=>verifySavedTwStock(s,{financial},quote,v,version,notices,baselineAt,day);
test('programming failure can be recovered only from unchanged official financials and previously validated same-session quote',()=>{
 assert.equal(verify().ok,true);
 assert.equal(verify({...stock,sourceError:'財報來源：來源HTTP 402: api.finmindtrade.com'}).ok,true);
 assert.equal(verify({...stock,sourceError:'Google price mismatch'}).ok,false);
 assert.equal(verify({...stock,priceDate:'2026-12-02'}).ok,false);
});
test('changed financial versions, financial metrics and corrected-price evidence remain blocked',()=>{
 assert.equal(verify(stock,{...version,token:'new-version'}).ok,false);
 assert.equal(verify({...stock,financial:{...financial,cfo_margin:.1}}).ok,false);
 assert.equal(verify({...stock,priceValidation:{...stock.priceValidation,googleClose:101}}).ok,false);
});
test('new cash-flow correction notice blocks recovery despite identical income-period version',()=>{
 const notice={'公司代號':'2330','主旨':'更正現金流量','發言日期':'1151203','發言時間':'090000'};
 assert.equal(verify(stock,version,[notice]).ok,false);
 assert.equal(verify(stock,version,[{...notice,'發言日期':'1151201'}]).ok,true);
 assert.equal(verify(stock,version,[{...notice,'發言日期':'unknown'}]).ok,false);
});
test('shared TW/US builder rejects an unknown financial version presented as a successful observation',async()=>{
 const prior={markets:{TW:{stocks:[stock],macro:{marketAsOf:day}}}};
 await assert.rejects(rebuildVerifiedMarket(prior,'TW',[{...stock,sourceError:null,financialPending:true}],{marketAsOf:day},'2026-12-03T15:00:00Z'),/Pending financial source/);
});
