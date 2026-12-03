export async function refreshIsolated(old, refresh, at, bars) {
  try { return await refresh(); }
  catch (error) {
    return {...old, integrity:false, sourceError:String(error.message||error).slice(0,500),
      lastAttemptAt:at, researchRank:null, ...(bars?{_bars:bars}:{})};
  }
}
export function coverageFor(stocks, day, lastCompleteDate) {
  const affected=stocks.filter(s=>s.sourceError).map(s=>s.symbol);
  const inactive=stocks.filter(s=>s.marketEvent&&!s.sourceError).length;
  return {status:affected.length?'PARTIAL':'COMPLETE',day,expected:stocks.length,
    updated:stocks.length-affected.length-inactive,inactive,retained:affected.length,
    affected,lastCompleteDate:affected.length?lastCompleteDate:day};
}
export function validCoverage(macro, stocks) {
  const c=macro.quoteCoverage;
  if(!c||c.status!=='PARTIAL'||c.day!==macro.marketAsOf||macro.marketComplete!==false||
     !Array.isArray(c.affected)||!c.affected.length||new Set(c.affected).size!==c.affected.length)return false;
  const actual=coverageFor(stocks,c.day,c.lastCompleteDate);
  return c.expected===stocks.length && ['updated','inactive','retained'].every(k=>c[k]===actual[k]) &&
    JSON.stringify([...c.affected].sort())===JSON.stringify(actual.affected.sort()) &&
    stocks.every(s=>!s.sourceError||(s.integrity===false&&s.priceDate<=c.day&&
      s.researchRank===null&&s.evaluation?.fresh===false&&!s.evaluation?.primary&&!s.evaluation?.buy_hold));
}
export function retainedQuote(stock,macro) {
  return macro.marketComplete===false && macro.quoteCoverage?.status==='PARTIAL' &&
    macro.quoteCoverage.affected.includes(stock.symbol) && stock.integrity===false &&
    typeof stock.sourceError==='string' && stock.sourceError.length>0 && stock.priceDate<=macro.marketAsOf;
}
