import assert from 'node:assert/strict';
import test from 'node:test';
import {threeReportEntry, threeReportMetrics} from '../engine/three-report-entry.mjs';

const periods = ['2026-03-31', '2026-06-30', '2026-09-30'];
const gate = (growth, margin, dates = periods) => threeReportEntry(
  dates.map((period, i) => ({period, revenueGrowth: growth[i], operatingMargin: margin[i]})),
  periods.at(-1),
);

test('two declines totaling exactly five or ten percentage points block entry', () => {
  const both = gate([.3, .25, .2], [.2, .18, .15]);
  assert.equal(both.status, 'blocked');
  assert.equal(both.reasons.length, 2);
  assert.equal(gate([null, .25, .2], [.2, .18, .15]).status, 'blocked');
  assert.equal(gate([.3, .29, .201], [.2, .18, .151]).status, 'pass');
});

test('a single decline or bounce does not trigger the three-report gate', () => {
  assert.equal(gate([.3, .17, .18], [.2, .20, .14]).status, 'pass');
});

test('missing numbers, missing fiscal quarters or a stale window are insufficient', () => {
  assert.equal(gate([.3, null, .18], [.2, .19, .18]).status, 'insufficient');
  assert.equal(gate([.3, .25, .18], [.2, .19, .18], ['2025-12-31', ...periods.slice(1)]).status, 'insufficient');
  assert.equal(gate([.3, .25, .18], [.2, .19, .18], ['2025-12-31', ...periods.slice(0, 2)]).status, 'insufficient');
});

test('each financial release uses its own trailing four quarters and comparison year', () => {
  const dates = ['2024-06-30', '2024-09-30', '2024-12-31', '2025-03-31', '2025-06-30',
    '2025-09-30', '2025-12-31', ...periods];
  const result = threeReportMetrics(dates.map((date, i) => ({
    date, revenue: i < 6 ? 100 : 150, operatingIncome: 20,
  })), periods.at(-1));
  assert.deepEqual(result.periods.map(p => p.revenueGrowth), [.25, .375, .5]);
  assert.deepEqual(result.periods.map(p => p.operatingMargin), [80/500, 80/550, 80/600]);
  assert.equal(result.status, 'pass');
});
