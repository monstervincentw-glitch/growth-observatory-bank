import policy from './split-basis-policy.json' with { type: 'json' };

export const PREFIX = 'CORPORATE_ACTION_BASIS_UNVERIFIED:';

// Applies only to the bank research copy. Do not infer the shares outstanding
// from the split ratio, or overwrite the verified price or raw SEC filing.
export function applyBankShareBasisGate(stock, cutoff) {
  const event = policy[stock.key];
  if (!event || cutoff < event.tradingDate || stock.priceDate < event.tradingDate) return stock;
  const f = stock.financial;
  const evidence = event.verifiedShareObservation;
  if (evidence?.basis === 'post_split' && evidence.source && Number.isFinite(evidence.count) &&
      evidence.count > 0 && evidence.date >= event.tradingDate && evidence.date <= stock.priceDate &&
      evidence.date === f.shares_date && evidence.count === f.shares) return stock;
  // Preserve a true quote failure rather than misclassifying it as known-good.
  if (stock.sourceError && !stock.sourceError.startsWith(PREFIX)) return stock;
  if (stock.sourceError?.startsWith(PREFIX) && stock.integrity === false &&
      stock.features.market_cap_estimate === null && stock.features.price_sales === null &&
      stock.researchRank === null) return stock;
  return { ...stock, integrity: false, researchRank: null,
    sourceError: `${PREFIX} ${stock.symbol} ${event.tradingDate} ${event.ratio}；保留收盤價，拆股後股數待核對。`,
    features: { ...stock.features, market_cap_estimate: null, price_sales: null } };
}

export function preSplitCompleteDate(stock) {
  return stock.sourceError?.startsWith(PREFIX) ? policy[stock.key]?.lastCompleteBeforeSplit : undefined;
}
