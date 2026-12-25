import {readFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
// Industry-relative benchmarks consume close/adjusted close only. Never invent
// an ETF high/low when two feeds repeat an internally impossible daily bound.
import {dailyBoundsAgree} from './quality.ts';
export function referenceRows(data,ticker,cutoff,minimum=252){
 const x=data?.chart?.result?.[0];
 if(data?.chart?.error||x?.meta?.symbol!==ticker||x.meta.currency!=='USD')throw Error('Reference identity/currency mismatch');
 const q=x.indicators?.quote?.[0],adj=x.indicators?.adjclose?.[0]?.adjclose;
 if(!q||!adj||!Array.isArray(x.timestamp))throw Error('Missing reference series');
 const fmt=new Intl.DateTimeFormat('en-CA',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit'});
 const bars=[],issues=[];
 for(let i=0;i<x.timestamp.length;i++){
  const parts=fmt.formatToParts(new Date(x.timestamp[i]*1000)),get=k=>parts.find(p=>p.type===k).value;
  const date=`${get('year')}-${get('month')}-${get('day')}`;if(date>cutoff)continue;
  if(![q.open[i],q.close[i],q.volume[i],adj[i]].every(v=>typeof v==='number'&&Number.isFinite(v)&&v>0))throw Error('Incomplete reference price');
  const bar={date,time:x.timestamp[i]*1000,open:q.open[i],close:q.close[i],volume:q.volume[i],adjClose:adj[i],adjOpen:q.open[i]*adj[i]/q.close[i]};
  if(!dailyBoundsAgree({...bar,high:q.high?.[i],low:q.low?.[i]})){
   if(date!==cutoff)throw Error('Earlier unverified reference bounds require separate review');
   issues.push({date,originalHigh:q.high?.[i],originalLow:q.low?.[i]});
   Object.assign(bar,{referenceOnly:true,boundsStatus:'UNVERIFIED_NOT_USED'});
  }else Object.assign(bar,{high:q.high[i],low:q.low[i]});
  bars.push(bar);
 }
 if(bars.length<minimum||bars.at(-1)?.date!==cutoff)throw Error('Missing required reference sessions');
 for(let i=1;i<bars.length;i++){
  const a=bars[i-1],b=bars[i];if(a.date>=b.date)throw Error('Unordered or duplicate reference sessions');
  const adjusted=b.adjClose/a.adjClose,raw=b.close/a.close;
  if(i>=bars.length-126&&Math.abs(adjusted-1)>.30&&Math.abs(adjusted/raw-1)>.005)throw Error('Unexplained reference adjustment change');
 }
 return {bars,issues};
}
export function confirmReferenceClose(bar,raw,ticker){
 const rows=raw.filter(r=>r.stock_id===ticker&&r.date===bar.date);
 if(rows.length!==1)throw Error('Missing unique independent reference close');
 const r=rows[0],same=(a,b)=>Number.isFinite(b)&&b>0&&Math.abs(a-b)<=1e-5*Math.max(a,b);
 if(!same(bar.open,Number(r.Open))||!same(bar.close,Number(r.Close)))throw Error('Independent reference open/close mismatch');
 return {...bar,referenceEvidence:{source:'Yahoo daily + FinMind USStockPrice',date:bar.date,primaryClose:bar.close,secondaryClose:Number(r.Close),boundsVerified:false,usage:'INDUSTRY_RELATIVE_CLOSE_ONLY_NOT_TRADE_OHLC'}};
}

export async function savedReferenceClose(ticker,day){
 let book;try{book=JSON.parse(await readFile(new URL('../data/reference-close-evidence.json',import.meta.url),'utf8'));}catch(error){if(error.code==='ENOENT')return null;throw error;}
 const item=book[ticker]?.[day];if(!item)return null;
 if(book.schema!==1||!item.url.startsWith('https://api.finmindtrade.com/api/v4/data?')||createHash('sha256').update(item.raw).digest('hex')!==item.sha256)throw Error('Saved reference source hash mismatch');
 const response=JSON.parse(item.raw);if(response.status!==200||!Array.isArray(response.data))throw Error('Invalid saved reference response');
 return response.data;
}
