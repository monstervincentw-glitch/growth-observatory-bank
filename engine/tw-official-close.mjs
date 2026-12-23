import {readFile,writeFile,mkdir} from 'node:fs/promises';
import {gzipSync,gunzipSync} from 'node:zlib';
import {monitoredFetch} from './update-diagnostics.mjs';

const pending = new Map();
const number = value => Number(String(value).replaceAll(',',''));

export function twseQuotes(report, day) {
  if (report.stat !== 'OK' || report.date !== day.replaceAll('-',''))
    throw Error('TWSE report is not the requested closed session');
  const table = report.tables?.find(t => t.fields?.includes('證券代號') && t.fields?.includes('開盤價'));
  if (!table) throw Error('TWSE daily OHLC table is absent');
  const index = name => table.fields.indexOf(name);
  const quotes = {};
  for (const row of table.data) {
    const symbol = row[index('證券代號')];
    quotes[symbol] = {date:day,open:number(row[index('開盤價')]),high:number(row[index('最高價')]),
      low:number(row[index('最低價')]),close:number(row[index('收盤價')]),volume:number(row[index('成交股數')])};
  }
  return quotes;
}

export async function officialTwseQuote(root, day, symbol) {
  const key = root+'|'+day;
  if (!pending.has(key)) pending.set(key,(async () => {
    const path = `${root}/market-prices/TW/official-${day}.json.gz`;
    let saved;
    try { saved = JSON.parse(gunzipSync(await readFile(path))); }
    catch (error) { if (error.code !== 'ENOENT') throw error; }
    if (!saved) {
      const url = `https://www.twse.com.tw/exchangeReport/MI_INDEX?response=json&date=${day.replaceAll('-','')}&type=ALLBUT0999`;
      const response = await monitoredFetch(url,{headers:{'User-Agent':'GrowthObservatory/1.0'},signal:AbortSignal.timeout(25000)});
      if (!response.ok) throw Error('TWSE daily report HTTP '+response.status);
      const report = await response.json();
      twseQuotes(report,day);
      saved = {schema:1,day,source:'TWSE MI_INDEX',sourceUrl:url,observedAt:new Date().toISOString(),report};
      await mkdir(`${root}/market-prices/TW`,{recursive:true});
      await writeFile(path,gzipSync(JSON.stringify(saved)),{flag:'wx'});
    }
    if (saved.day !== day || saved.source !== 'TWSE MI_INDEX') throw Error('TWSE cached source identity mismatch');
    return {saved,quotes:twseQuotes(saved.report,day)};
  })());
  const {saved,quotes} = await pending.get(key);
  if (!quotes[symbol]) throw Error('TWSE daily quote absent: '+symbol);
  return {quote:quotes[symbol],source:saved.source,sourceUrl:saved.sourceUrl,observedAt:saved.observedAt};
}

export function confirmTaiwanBar(bars, stock, official, day) {
  const q = official.quote, last = bars.at(-1), history = stock.history || [];
  if (stock.market !== 'TW' || !stock.integrity || stock.priceDate !== day || stock.priceValidation?.cutoff !== day ||
      !last || last.date > day || q.date !== day ||
      ![stock.close,stock.priceValidation.referenceClose].every(v => Number.isFinite(v) && v>0) ||
      !['open','high','low','close','volume'].every(k => Number.isFinite(q[k]) && q[k]>0) ||
      q.low>Math.min(q.open,q.close) || q.high<Math.max(q.open,q.close) ||
      Math.abs(q.close-stock.close)>0.005001 || Math.abs(q.close-stock.priceValidation.referenceClose)>0.005001)
    throw Error('TWSE daily quote does not corroborate the published close');
  const published = new Map(history.map(p => [p.date,p.close]));
  const overlaps = bars.filter(b => b.date<day && Number.isFinite(published.get(b.date)) && published.get(b.date)>0).slice(-20);
  const target = published.get(day), prior = overlaps.at(-1);
  if (overlaps.length<3 || !prior || !Number.isFinite(target) || target<=0)
    throw Error('Published Taiwan adjusted history has no verifiable overlap');
  if (last.date<day && history.filter(p => p.date<day).at(-1)?.date!==last.date)
    throw Error('Official Taiwan append would skip an unarchived session');
  const scale = prior.adjClose/published.get(prior.date);
  if (!Number.isFinite(scale) || scale<=0 || overlaps.some(b => Math.abs(b.adjClose/(published.get(b.date)*scale)-1)>1e-5))
    throw Error('Taiwan adjusted history changed its return basis');
  // The published history is the already-observed adjusted close series.
  // Bridge it to this provider's prior-day basis; never copy raw Google close
  // into adjusted prices or alter any earlier bar.
  const adjClose = target*scale;
  const corrected = {...last,...q,time:Date.parse(day+'T09:00:00+08:00'),adjClose,adjOpen:q.open*adjClose/q.close,
    verifiedSource:official.source,sourceUrl:official.sourceUrl};
  return {bars:[...(last.date===day?bars.slice(0,-1):bars),corrected],audit:{date:day,symbol:stock.symbol,
    mode:'TWSE_OHLC_AND_PUBLISHED_ADJUSTED_HISTORY',providerClose:last.date===day?last.close:null,officialClose:q.close,
    source:official.source,sourceUrl:official.sourceUrl,observedAt:official.observedAt,
    publishedAt:stock.observedAt,adjustmentOverlap:prior.date,adjustmentScale:scale}};
}
