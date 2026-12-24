// Reconcile each quote against its own session. A retained older quote never
// corroborates today's close; today's Yahoo bar needs independent FinMind data.
import {reconcileClose} from './close-agreement.mjs';
import {retainedQuote} from './partial-quotes.mjs';
import {validateBars} from './quality.ts';

export function staleRetainedUSQuote(stock,macro,day){
 return stock.market==='US' && macro.marketAsOf===day &&
  retainedQuote(stock,macro) && stock.priceDate<day;
}
export function confirmRetainedUSClose(bars,stock,raw,day,macro){
 if(!staleRetainedUSQuote(stock,macro,day))throw Error('Expected explicitly retained earlier US session');
 if(stock.priceValidation?.cutoff!==stock.priceDate)throw Error('Retained quote has no matching saved validation date');
 const current=bars.at(-1),anchor=bars.find(b=>b.date===stock.priceDate);
 if(current?.date!==day||!anchor)throw Error('Missing primary current session or retained-price overlap');
 const gap=(Date.parse(day)-Date.parse(stock.priceDate))/86400000;
 if(!(gap>0&&gap<=7))throw Error('Retained price overlap exceeds seven days');
 validateBars([current],1);
 if(!(Number.isFinite(anchor.adjClose)&&anchor.adjClose>0))throw Error('Invalid saved adjusted-price overlap');
 reconcileClose(anchor.close,stock.close);
 if(!Array.isArray(raw)||raw.some(r=>r.stock_id!==stock.symbol||r.date<stock.priceDate||r.date>day)||
    new Set(raw.map(r=>r.date)).size!==raw.length)throw Error('Independent source symbol or session mismatch');
 const secondary=raw.find(r=>r.date===day),overlap=raw.find(r=>r.date===stock.priceDate);
 if(!secondary||!overlap)throw Error('Missing independent current session or retained-price overlap');
 for(const r of raw){
  const b={date:r.date,open:Number(r.Open),high:Number(r.High),low:Number(r.Low),close:Number(r.Close),
   volume:Number(r.Volume),adjClose:Number(r.Adj_Close)};
  validateBars([b],1);
 }
 reconcileClose(anchor.close,Number(overlap.Close));
 for(const [key,field] of [['open','Open'],['high','High'],['low','Low'],['close','Close']])
  reconcileClose(current[key],Number(secondary[field]));
 const primaryReturn=current.adjClose/anchor.adjClose,secondaryReturn=Number(secondary.Adj_Close)/Number(overlap.Adj_Close);
 if(!Number.isFinite(primaryReturn)||!Number.isFinite(secondaryReturn)||Math.abs(primaryReturn/secondaryReturn-1)>.001)
  throw Error('Independent adjusted-return overlap mismatch');
 return {bars,audit:{symbol:stock.symbol,date:day,mode:'retained_prior_session_two_source_current_close',
  primarySource:'Yahoo daily OHLCV',secondarySource:'FinMind USStockPrice',
  retainedPriceDate:stock.priceDate,retainedClose:stock.close,primaryClose:current.close,
  secondaryClose:Number(secondary.Close),primaryAdjustedReturn:primaryReturn,secondaryAdjustedReturn:secondaryReturn,
  publishedSnapshotChanged:false,poolAdmissionChanged:false}};
}
