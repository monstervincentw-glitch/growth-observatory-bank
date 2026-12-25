// Reuse acquired, hash-checked reference bars; never reconstruct a missing price.
import {readFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {validateBars,requireClose} from './quality.ts';
const sha=s=>createHash('sha256').update(s).digest('hex');
export function verifiedSavedBenchmark(book,ticker,cutoff){
 if(book.schema!==1||book.ticker!==ticker||book.cutoff!==cutoff||sha(book.lastSessionRaw)!==book.lastSessionSHA256||sha(JSON.stringify(book.prices))!==book.pricesSHA256)throw Error('Saved reference identity/hash mismatch');
 const x=JSON.parse(book.lastSessionRaw).chart?.result?.[0],last=book.prices.at(-1);
 if(x?.meta?.symbol!==ticker||x.meta.currency!=='USD'||x.timestamp?.length!==1||last.date!==cutoff||last.time!==x.timestamp[0]*1000||last.close!==x.indicators.quote[0].close[0]||last.adjClose!==x.indicators.adjclose[0].adjclose[0])throw Error('Saved reference last session mismatch');
 return requireClose(validateBars(book.prices).bars,cutoff);
}
export async function poolBenchmark(ticker,market,cutoff){
 if(ticker==='QQQ'&&market==='US'&&cutoff==='2026-12-24'){
  const book=JSON.parse(await readFile(new URL('../data/qqq-reference-20261224.json',import.meta.url)));
  return verifiedSavedBenchmark(book,ticker,cutoff);
 }
 const {yahooReference}=await import('./providers.ts');
 return yahooReference(ticker,market,cutoff);
}
