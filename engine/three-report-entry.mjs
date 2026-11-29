// The live buy/add screen uses the three most recent consecutive fiscal quarters.
const finite = Number.isFinite;
const gapDays = (a, b) => (Date.parse(b) - Date.parse(a)) / 86_400_000;
const adjacent = (a, b) => gapDays(a, b) >= 60 && gapDays(a, b) <= 120;
const EPSILON = 1e-12;
const runsDown = (values, drop) => values.every(finite) &&
  values[0] > values[1] + EPSILON && values[1] > values[2] + EPSILON &&
  values[0] - values[2] >= drop - EPSILON;

export function threeReportEntry(periods, latestPeriod) {
  const growth = periods.map(p => p.revenueGrowth);
  const margin = periods.map(p => p.operatingMargin);
  const consecutive = periods.length === 3 && periods.at(-1).period === latestPeriod &&
    periods.slice(1).every((p, index) => adjacent(periods[index].period, p.period));
  const reasons = [];
  if (consecutive && runsDown(margin, .05)) reasons.push('近三份財報 TTM 營益率連降兩次、累計至少 5 個百分點');
  if (consecutive && runsDown(growth, .10)) reasons.push('近三份財報 TTM 營收年增率連降兩次、累計至少 10 個百分點');
  const status = reasons.length ? 'blocked' : consecutive && growth.every(finite) && margin.every(finite)
    ? 'pass' : 'insufficient';
  return {status, periods, reasons};
}

// Revenue growth needs eight consecutive quarters. Each margin needs four
// operating-income values for the same four quarters used in the denominator.
export function threeReportMetrics(rows, latestPeriod) {
  const end = rows.findIndex(row => row.date === latestPeriod);
  if (end < 0) return threeReportEntry([], latestPeriod);
  const metrics = rows.slice(Math.max(0, end - 2), end + 1).map((row, offset, selected) => {
    const index = end + offset - selected.length + 1;
    const recent = rows.slice(Math.max(0, index - 7), index + 1);
    const lastFour = recent.slice(-4);
    const valid = (values, count) => values.length === count &&
      values.every((q, i) => finite(q.revenue) && q.revenue > 0 && (!i || adjacent(values[i-1].date, q.date)));
    const revenue = valid(lastFour, 4) ? lastFour.reduce((sum, q) => sum + q.revenue, 0) : null;
    const prior = valid(recent, 8) ? recent.slice(0, 4).reduce((sum, q) => sum + q.revenue, 0) : null;
    return {period: row.date, revenueGrowth: prior === null ? null : revenue / prior - 1,
      operatingMargin: revenue !== null && lastFour.every(q => finite(q.operatingIncome))
        ? lastFour.reduce((sum, q) => sum + q.operatingIncome, 0) / revenue : null};
  });
  return threeReportEntry(metrics, latestPeriod);
}
