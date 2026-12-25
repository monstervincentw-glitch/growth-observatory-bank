// Recover only an explicitly missing daily close from a reported closing-auction
// print, confirmed by the same session's regular-market quote. Never interpolate.
import {dailyBoundsAgree} from './quality.ts';
const day=t=>new Intl.DateTimeFormat('en-CA',{timeZone:'America/New_York'}).format(new Date(t*1000));
const same=(a,b)=>Number.isFinite(a)&&Number.isFinite(b)&&a>0&&b>0&&Math.abs(a-b)<=1e-5*Math.max(a,b);
export function needsClosingAuction(data,ticker,cutoff){
 const x=data?.chart?.result?.[0];if(x?.meta?.symbol!==ticker||x.meta.currency!=='USD')return false;
 return x.timestamp?.some((t,i)=>day(t)===cutoff&&x.indicators?.quote?.[0]?.close?.[i]==null);
}
export function recoverClosingAuction(data,intraday,ticker,cutoff){
 if(!needsClosingAuction(data,ticker,cutoff))throw Error('No eligible missing close');
 const x=data.chart.result[0],z=intraday?.chart?.result?.[0],p=x.meta.currentTradingPeriod?.regular;
 if(!p||z?.meta?.symbol!==ticker||z.meta.currency!=='USD'||z.meta.dataGranularity!=='5m'||day(p.start)!==cutoff||day(p.end)!==cutoff||!Number.isInteger(p.end)||p.end<=p.start)throw Error('Wrong closing session');
 const zp=z.meta.currentTradingPeriod?.regular;
 if(zp?.start!==p.start||zp?.end!==p.end||!Number.isInteger(x.meta.regularMarketTime)||x.meta.regularMarketTime<p.end||x.meta.regularMarketTime>p.end+60||!same(x.meta.regularMarketPrice,z.meta.regularMarketPrice))throw Error('Unconfirmed official session-end quote');
 if(Object.values(x.events||{}).some(values=>Object.values(values).some(e=>day(e.date)===cutoff)))throw Error('Corporate action requires adjusted-price review');
 const indices=x.timestamp.map((t,i)=>day(t)===cutoff?i:-1).filter(i=>i>=0);
 const prints=z.timestamp.map((t,i)=>t===p.end?i:-1).filter(i=>i>=0);
 if(indices.length!==1||prints.length!==1)throw Error('Missing unique closing-auction print');
 const i=indices[0],k=prints[0],q=x.indicators.quote[0],a=x.indicators.adjclose?.[0]?.adjclose,v=z.indicators.quote[0];
 if(i<1||!a||!same(a[i-1],q.close[i-1])||a[i]!=null)throw Error('Unconfirmed previous adjustment basis');
 const close=v.close[k];
 if(!same(close,x.meta.regularMarketPrice)||!same(v.open[k],close)||!same(v.high[k],close)||!same(v.low[k],close)||!(v.volume[k]>0))throw Error('Auction print does not confirm settlement quote');
 const bar={open:q.open[i],close,high:q.high[i],low:q.low[i]};
 if(!dailyBoundsAgree(bar)||!(q.volume[i]>0))throw Error('Daily OHLCV is incomplete or inconsistent');
 const next=structuredClone(data);next.chart.result[0].indicators.quote[0].close[i]=close;next.chart.result[0].indicators.adjclose[0].adjclose[i]=close;
 return {data:next,evidence:{date:cutoff,ticker,source:'Yahoo reported closing auction and regular-market quote',auctionTime:p.end,quoteTime:x.meta.regularMarketTime,close,adjustmentBasis:'No current-session corporate action; previous adjusted and raw close agree',interpolated:false}};
}
