import test from 'node:test';
import assert from 'node:assert/strict';
import {reconcileClose} from '../engine/close-agreement.mjs';
test('GTM half-cent precision keeps precise daily price', () => {
  assert.equal(reconcileClose(3.174999952316284, 3.18).close, 3.174999952316284);
  assert.equal(reconcileClose(3.174999952316284, 3.18).mode, 'google_cent_precision');
  assert.equal(reconcileClose(3.174999952316284, 3.17).close, 3.174999952316284);
});
test('wrong cents, nonfinite values and large mismatches remain rejected', () => {
  for (const value of [3.19, 3.16, 0, NaN, undefined])
    assert.throws(() => reconcileClose(3.174999952316284, value));
  assert.throws(() => reconcileClose(100, 101));
  assert.throws(() => reconcileClose(3.17, 3.176));
});
