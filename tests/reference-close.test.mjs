import {test} from 'node:test';import assert from 'node:assert/strict';
import {referenceRows,confirmReferenceClose} from '../engine/reference-close.mjs';
const data=()=>({chart:{result:[{meta:{symbol:'IGV',currency:'USD'},timestamp:[1798135200],indicators:{quote:[{open:[104.02999877929688],close:[104.87000274658203],high:[105.13999938964844],low:[104.09500122070312],volume:[1924770]}],adjclose:[{adjclose:[104.87000274658203]}]}}]}});
const raw=[{stock_id:'IGV',date:'2026-12-24',Open:104.03,Close:104.87,Low:104.1}];
test('actual malformed ETF low is omitted and never fabricated',()=>{const r=referenceRows(data(),'IGV','2026-12-24',1);assert.equal(r.issues.length,1);const b=confirmReferenceClose(r.bars[0],raw,'IGV');assert.equal(b.low,undefined);assert.equal(b.high,undefined);assert.equal(b.close,104.87000274658203);assert.equal(b.referenceEvidence.boundsVerified,false);});
test('wrong identity, currency, missing sessions and duplicate dates block',()=>{let d=data();assert.throws(()=>referenceRows(d,'QQQ','2026-12-24',1));d.chart.result[0].meta.currency='EUR';assert.throws(()=>referenceRows(d,'IGV','2026-12-24',1));assert.throws(()=>referenceRows(data(),'IGV','2026-12-24',252));});
test('current prices cannot be approved with mismatched or old independent quotes',()=>{const b=referenceRows(data(),'IGV','2026-12-24',1).bars[0];for(const r of [[],[{...raw[0],Close:105}],[{...raw[0],date:'2026-12-23'}],[...raw,...raw]])assert.throws(()=>confirmReferenceClose(b,r,'IGV'));});

import {savedReferenceClose} from '../engine/reference-close.mjs';
test('saved response is bound to exact ticker/day and retains the independently acquired close',async()=>{assert.equal(await savedReferenceClose('QQQ','2026-12-24'),null);assert.equal(await savedReferenceClose('IGV','2026-12-23'),null);const rows=await savedReferenceClose('IGV','2026-12-24');assert.equal(rows[0].Close,104.87);});
