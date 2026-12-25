import {needsClosingAuction,recoverClosingAuction} from './closing-auction.mjs';
import {referenceRows,confirmReferenceClose,savedReferenceClose} from './reference-close.mjs';
import {monitoredFetch,reportedRateLimit} from './update-diagnostics.mjs';
import {captureFinMindIncome} from './tw-financial-reconciliation.mjs';
type Diagnostic = (code:number|string,provider?:string)=>void;
import {macroCutoff,liveMacroVintage,latestCpiVintage,scoreMacro,unavailableMacro,SERIES,type MacroSeriesInput} from './macro.ts';
export type {MacroSeriesInput} from './macro.ts';
import {threeReportMetrics} from './three-report-entry.mjs';
import type {Instrument,Financial,Market,Macro,Bar} from './types.ts';
import {finite,days} from './rules.ts';
import {sameCloseReusable,validateBars,requireClose,backfillTaiwan,dailyBoundsAgree} from './quality.ts';
const dayms=86400000;
const iso=(n:number)=>new Date(n).toISOString().slice(0,10);
const ms=(d:string)=>Date.parse(d.slice(0,10)+'T12:00:00Z');
const sum=(v:number[])=>v.reduce((a,b)=>a+b,0);
const mean=(v:number[])=>v.length?sum(v)/v.length:NaN;
export const latestClosedDate=(market:Market,now=new Date())=>{
 const tz=market==='US'?'America/New_York':'Asia/Taipei';const parts=new Intl.DateTimeFormat('en-CA',{timeZone:tz,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',hourCycle:'h23'}).formatToParts(now);
 const val=(t:string)=>parts.find(p=>p.type===t)!.value;const d=`${val('year')}-${val('month')}-${val('day')}`;
 let eligible=Number(val('hour'))>=(market==='US'?17:16)?d:iso(ms(d)-dayms);
 while([0,6].includes(new Date(ms(eligible)).getUTCDay()))eligible=iso(ms(eligible)-dayms);
 return eligible;
};
async function readJSON(url:string,headers:Record<string,string>={},diagnostic?:Diagnostic){
 const response=await monitoredFetch(url,{headers:{'User-Agent':'Mozilla/5.0 GrowthObservatory/1.0 personal research',...headers},signal:AbortSignal.timeout(22000)},diagnostic);
 if(!response.ok)throw new Error(`來源HTTP ${response.status}: ${new URL(url).hostname}${response.status===429?'（來源限流，本次不連續重試）':''}`);
 return response.json() as Promise<any>;
}
async function corroborateYahooBounds(ticker:string,bar:Bar,diagnostic?:Diagnostic):Promise<Bar>{
 const date=new Date(bar.date+'T00:00:00Z').getTime()/1000;
 const url=`https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(ticker)}?period1=${date}&period2=${date+86400}&interval=5m&includePrePost=false`;
 const x=(await readJSON(url,{},diagnostic)).chart?.result?.[0];
 const samePrice=(a:number,b:number)=>Math.abs(a-b)<=1e-5*Math.max(a,b);
 const periods=x?.meta?.tradingPeriods?.regular??x?.meta?.tradingPeriods??[];
 const period=Array.isArray(periods)?periods.flat().find(p=>p?.start===bar.time/1000):null;
 const q=x?.indicators?.quote?.[0];
 if(x?.meta?.symbol!==ticker||x?.meta?.dataGranularity!=='5m'||!period||!q||
    !Number.isInteger(period.end)||period.end<=period.start||(period.end-period.start)%300!==0||
    !Array.isArray(x.timestamp))throw new Error(`盤中行情缺少可核對的交易時段：${bar.date}`);
 const interval=x.timestamp.flatMap((t:number,i:number)=>t>=period.start&&t<period.end?[{t,
  open:q.open?.[i],close:q.close?.[i],high:q.high?.[i],low:q.low?.[i]}]:[]);
 const complete=interval.length===(period.end-period.start)/300&&interval.every((v,i)=>
  v.t===period.start+i*300&&[v.open,v.close,v.high,v.low].every(p=>Number.isFinite(p)&&p>0)&&dailyBoundsAgree(v));
 if(!complete||!samePrice(interval[0].open,bar.open)||!samePrice(interval.at(-1)!.close,bar.close))
  throw new Error(`日線開收盤與完整盤中行情未能吻合：${bar.date}`);
 const high=Math.max(...interval.map(v=>v.high)),low=Math.min(...interval.map(v=>v.low));
 // Replace only a bound contradicted by a traded daily endpoint. Preserve the
 // original daily total-return adjustment, the other bound and daily volume.
 const confirmed={...bar,high:bar.high!<Math.max(bar.open,bar.close)*(1-1e-5)?high:bar.high,
  low:bar.low!>Math.min(bar.open,bar.close)*(1+1e-5)?low:bar.low,verifiedBounds:'Yahoo 5m' as const};
 if(!dailyBoundsAgree(confirmed))throw new Error(`日線高低價無法由盤中行情核對：${bar.date}`);
 return confirmed;
}

export async function yahoo(ticker:string,market:Market,cutoff:string,diagnostic?:Diagnostic,minimumSessions=252):Promise<Bar[]>{
 const end=Math.floor((ms(cutoff)+2*dayms)/1000),start=Math.floor((ms(cutoff)-850*dayms)/1000);
 let obj=await readJSON(`https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(ticker)}?period1=${start}&period2=${end}&interval=1d&events=div%2Csplits`,{},diagnostic);
 let closingEvidence:any=null;
 if(market==='US'&&needsClosingAuction(obj,ticker,cutoff)){
  const first=Date.parse(cutoff+'T00:00:00Z')/1000;
  const auction=await readJSON(`https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(ticker)}?period1=${first}&period2=${first+86400}&interval=5m&includePrePost=false`,{},diagnostic);
  const recovered=recoverClosingAuction(obj,auction,ticker,cutoff);obj=recovered.data;closingEvidence=recovered.evidence;
 }
 const x=obj.chart?.result?.[0];if(!x)throw new Error('行情來源沒有有效結果');
 const q=x.indicators.quote[0],adj=x.indicators.adjclose?.[0]?.adjclose;
 const zone=market==='US'?'America/New_York':'Asia/Taipei';
 const fmt=new Intl.DateTimeFormat('en-CA',{timeZone:zone,year:'numeric',month:'2-digit',day:'2-digit'});
 const rows:Bar[]=[];
 for(let k=0;k<x.timestamp.length;k++){
  const p=fmt.formatToParts(new Date(x.timestamp[k]*1000));const val=(t:string)=>p.find(v=>v.type===t)!.value;const d=`${val('year')}-${val('month')}-${val('day')}`;
  if(d>cutoff||!(q.open[k]>0&&q.close[k]>0&&adj?.[k]>0&&q.volume[k]>0))continue;
  rows.push({date:d,time:x.timestamp[k]*1000,open:q.open[k],close:q.close[k],adjClose:adj[k],adjOpen:q.open[k]*adj[k]/q.close[k],volume:q.volume[k],high:q.high[k],low:q.low[k],...(closingEvidence?.date===d?{closingEvidence}:{})});
 }
 if(market==='US')for(const [i,bar] of rows.entries()){
  if(!Number.isFinite(bar.high)||!Number.isFinite(bar.low)||dailyBoundsAgree(bar))continue;
  // Yahoo's 5-minute history expires. Keep the corroborated ETSY opening print
  // available for replay while the faulty daily bar remains in the lookback.
  if(ticker==='ETSY'&&bar.date==='2026-11-13'&&bar.time===1794580200000&&
     Math.abs(bar.open-87.90)<1e-5&&Math.abs(bar.low!-88.01)<1e-5&&bar.close===89&&bar.high===90){
   rows[i]={...bar,low:87.9000015258789,verifiedBounds:'Yahoo 5m'};
  }else{
   rows[i]=await corroborateYahooBounds(ticker,bar,diagnostic);
  }
 }
 return validateBars(rows,minimumSessions).bars;
}
export async function yahooReference(ticker:string,market:Market,cutoff:string):Promise<Bar[]>{
 if(market!=='US')return yahoo(ticker,market,cutoff);
 try{return await yahoo(ticker,market,cutoff);}catch(error){
  if(!/日線|盤中行情/.test(String(error instanceof Error?error.message:error)))throw error;
 }
 const end=Math.floor((ms(cutoff)+2*dayms)/1000),start=Math.floor((ms(cutoff)-850*dayms)/1000);
 const data=await readJSON(`https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(ticker)}?period1=${start}&period2=${end}&interval=1d&events=div%2Csplits`);
 const result=referenceRows(data,ticker,cutoff);
 for(const issue of result.issues){
  const rows=(await savedReferenceClose(ticker,issue.date))??await finmind('USStockPrice',ticker,issue.date,issue.date);
  const index=result.bars.findIndex(b=>b.date===issue.date);
  result.bars[index]=confirmReferenceClose(result.bars[index],rows,ticker);
 }
 return result.bars;
}

export async function finmind(dataset:string,symbol?:string,start='2018-01-01',end=iso(Date.now()),diagnostic?:Diagnostic){
 const q=new URLSearchParams({dataset,start_date:start,end_date:end});if(symbol)q.set('data_id',symbol);
 const obj=await readJSON('https://api.finmindtrade.com/api/v4/data?'+q,{},diagnostic);
 if(obj.status!==200 && ([402,429].includes(Number(obj.status)) || /quota|rate.?limit|too many|upper limit|限流|頻率|上限/i.test(String(obj.msg??''))))throw reportedRateLimit('api.finmindtrade.com',diagnostic);
 if(obj.status!==200||!Array.isArray(obj.data))throw new Error(`FinMind ${dataset}: ${obj.msg||'來源格式異常'}`);
 return obj.data as any[];
}
async function finishRequests<T extends readonly unknown[]>(requests:T):Promise<{[K in keyof T]:Awaited<T[K]>}>{
 const results=await Promise.allSettled(requests);
 const failed=results.find(r=>r.status==='rejected');
 if(failed)throw failed.reason;
 return results.map(r=>(r as PromiseFulfilledResult<unknown>).value) as {[K in keyof T]:Awaited<T[K]>};
}
export async function taiwanBenchmark(cutoff:string,diagnostic?:Diagnostic):Promise<{bars:Bar[],dates:string[]}>{
 const start=iso(ms(cutoff)-850*dayms);
 const [prices,divs,calendar]=await finishRequests([finmind('TaiwanStockPrice','0052',start,cutoff,diagnostic),finmind('TaiwanStockDividendResult','0052',start,cutoff,diagnostic),finmind('TaiwanStockTradingDate',undefined,start,cutoff,diagnostic)] as const);
 const dividends=new Map<string,number>();for(const r of divs)dividends.set(r.date,(dividends.get(r.date)||0)+Number(r.stock_and_cache_dividend));
 const rows=prices.filter(r=>r.open>0&&r.close>0&&r.Trading_Volume>0).sort((a,b)=>a.date.localeCompare(b.date));
 let wealth=1;const result:Bar[]=[];
 for(let n=0;n<rows.length;n++){
  const r=rows[n];const split=r.date==='2025-11-26'?7:1;
  if(n){const change=(r.close*split+(dividends.get(r.date)||0))/rows[n-1].close;if(Math.abs(change-1)>.20)throw new Error('0052可能有新的分割／行情異常，暫停背離訊號');wealth*=change;}
  result.push({date:r.date,time:Date.parse(r.date+'T09:00:00+08:00'),open:r.open,close:r.close,adjClose:wealth,adjOpen:wealth*r.open/r.close,volume:r.Trading_Volume});
 }
 if(result.length<252)throw new Error('0052有效歷史不足');
 return {bars:result,dates:calendar.map(r=>r.date).filter((d:string)=>d>=start&&d<=cutoff)};
}
const tags:Record<string,string[]>={revenue:['RevenueFromContractWithCustomerExcludingAssessedTax','Revenues','SalesRevenueNet','SalesRevenueGoodsNet','RevenueFromContractWithCustomerIncludingAssessedTax'],op:['OperatingIncomeLoss'],cfo:['NetCashProvidedByUsedInOperatingActivities'],shares:['CommonStockSharesOutstanding','EntityCommonStockSharesOutstanding']};
interface Fact {start?:string;end:string;filed:string;val:number;priority:number;days?:number;derived?:boolean;}
function knownFacts(payload:any,metric:string,asof:string,historyDays=1100):Fact[]{
 const cutoff=iso(ms(asof)-2*dayms);let rows:Fact[]=[];
 for(const [priority,tag] of tags[metric].entries())for(const taxonomy of ['us-gaap','dei','ifrs-full']){
  const a=payload.facts?.[taxonomy]?.[tag]?.units?.[metric==='shares'?'shares':'USD']||[];
  rows.push(...a.filter((r:any)=>['10-K','10-K/A','10-Q','10-Q/A','20-F','20-F/A','40-F','6-K'].includes(r.form)&&r.filed&&r.end&&finite(r.val)&&r.filed<=cutoff&&r.end<=asof&&ms(r.end)>=ms(asof)-historyDays*dayms).map((r:any)=>({...r,priority})));
 }
 rows.sort((a,b)=>b.filed.localeCompare(a.filed)||a.priority-b.priority);
 const used=new Set<string>();return rows.filter(r=>{const key=(r.start||'')+'|'+r.end;if(used.has(key))return false;used.add(key);return true;});
}
function quarters(payload:any,metric:string,asof:string,historyDays=1100):Fact[]{
 const known=knownFacts(payload,metric,asof,historyDays).filter(r=>r.start).map(r=>({...r,days:Math.round((ms(r.end)-ms(r.start!))/dayms)+1}));const q:Fact[]=[];
 for(const r of known){
  if(r.days!>=60&&r.days!<=120)q.push({...r,derived:false});
  else if(r.days!>=140&&r.days!<=400){
   const previous=known.filter(p=>Math.abs(ms(p.start!)-ms(r.start!))<=3*dayms&&ms(r.end)-ms(p.end)>=60*dayms&&ms(r.end)-ms(p.end)<=120*dayms&&p.days!<r.days!).sort((a,b)=>b.end.localeCompare(a.end)||b.filed.localeCompare(a.filed))[0];
   if(previous)q.push({...r,start:iso(ms(previous.end)+dayms),val:r.val-previous.val,filed:r.filed>previous.filed?r.filed:previous.filed,derived:true});
  }
 }
 q.sort((a,b)=>a.end.localeCompare(b.end)||b.filed.localeCompare(a.filed)||Number(a.derived)-Number(b.derived));const used=new Set<string>();return q.filter(r=>{if(used.has(r.end))return false;used.add(r.end);return true;});
}
export function secThreeReportEntry(payload:any,asof:string,latestPeriod:string|null|undefined){
 const operating=new Map(quarters(payload,'op',asof,1460).map(row=>[row.end,row.val]));
 return threeReportMetrics(quarters(payload,'revenue',asof,1460).map(row=>({
  date:row.end,revenue:row.val,operatingIncome:operating.get(row.end)??null
 })),latestPeriod);
}
export function secFinancial(payload:any,asof:string):Financial{
 const revenue=quarters(payload,'revenue',asof).slice(-8);
 const invalid:Financial={financial_status:'insufficient_quarterly_revenue',revenue_growth:null,quarterly_growth:null,operating_margin:null,cfo_margin:null,revenue_ttm:null,financial_age_days:null,fundamental_release_key:null};
 if(revenue.length!==8||revenue.some(r=>r.val<=0)||revenue.some((r,k)=>k&&Math.abs(ms(r.end)-ms(revenue[k-1].end))<60*dayms)||revenue.some((r,k)=>k&&ms(r.end)-ms(revenue[k-1].end)>120*dayms))return invalid;
 const latest=revenue.slice(-4),ends=new Set(latest.map(r=>r.end));const total=sum(latest.map(r=>r.val)),prior=sum(revenue.slice(0,4).map(r=>r.val));
 const op=quarters(payload,'op',asof).filter(r=>ends.has(r.end)),cf=quarters(payload,'cfo',asof).filter(r=>ends.has(r.end));
 const shares=knownFacts(payload,'shares',asof).sort((a,b)=>b.end.localeCompare(a.end)||b.filed.localeCompare(a.filed)||a.priority-b.priority)[0];
 const used=[...revenue,...op,...cf,...(shares?[shares]:[])];
 const f:Financial={financial_status:op.length===4&&cf.length===4?'ok':'incomplete_financial_fields',revenue_growth:total/prior-1,quarterly_growth:revenue[7].val/revenue[3].val-1,
  growth_acceleration:revenue[7].val/revenue[3].val-revenue[6].val/revenue[2].val,operating_margin:op.length===4?sum(op.map(r=>r.val))/total:null,cfo_margin:cf.length===4?sum(cf.map(r=>r.val))/total:null,revenue_ttm:total,
  shares:shares?.val??null,shares_date:shares?.end??null,shares_filed:shares?.filed??null,latest_period:revenue[7].end,max_input_filed:used.map(r=>r.filed).sort().at(-1)||null,
  financial_age_days:days(asof,revenue[7].end),fundamental_release_key:null,financial_event_date:used.map(r=>r.filed).sort().at(-1)||null,date_basis:'SEC實際申報日加2天'};
 f.fundamental_release_key=[f.latest_period,f.revenue_growth,f.operating_margin,f.cfo_margin].join('|');return f;
}
export function twFinancial(income:any[],cashflow:any[],asof:string):Financial{
 const pivot=(rows:any[])=>{const out=new Map<string,Record<string,number>>();for(const r of rows){if(r.date>asof)continue;out.set(r.date,{...(out.get(r.date)||{}),[r.type]:r.value===null?NaN:Number(r.value)});}return out;};
 const inc=pivot(income),cf=pivot(cashflow);const dates=[...inc.keys()].sort();
 const value=(map:Map<string,Record<string,number>>,date:string,keys:string[])=>{for(const k of keys){const v=map.get(date)?.[k];if(finite(v))return v;}return NaN;};
 const rows=dates.map(date=>{const year=date.slice(0,4),month=Number(date.slice(5,7));const q=Math.ceil(month/3);const previous=q===1?null:dates.find(d=>d.slice(0,4)===year&&Math.ceil(Number(d.slice(5,7))/3)===q-1);
  const c=value(cf,date,['CashFlowsFromOperatingActivities','NetCashInflowFromOperatingActivities']);const pc=previous?value(cf,previous,['CashFlowsFromOperatingActivities','NetCashInflowFromOperatingActivities']):NaN;
  return{date,revenue:value(inc,date,['Revenue','OperatingRevenue']),op:value(inc,date,['OperatingIncome','OperatingProfit']),cfo:q===1?c:c-pc};});
 const at=(end:number)=>{const a=rows.slice(end-3,end+1);return a.length===4&&a.every((r,k)=>finite(r.revenue)&&r.revenue>0&&(!k||days(r.date,a[k-1].date)>=60&&days(r.date,a[k-1].date)<=120))?a:null;};
 const calc=(end:number)=>{const a=at(end),b=at(end-4);if(!a||!b)return null;const rev=sum(a.map(r=>r.revenue));return{growth:rev/sum(b.map(r=>r.revenue))-1,quarter:a[3].revenue/b[3].revenue-1,op:a.every(r=>finite(r.op))?sum(a.map(r=>r.op))/rev:NaN,cfo:a.every(r=>finite(r.cfo))?sum(a.map(r=>r.cfo))/rev:NaN,revenue:rev};};
 const n=rows.length-1,last=rows.at(-1),x=calc(n),prior=calc(n-1);
 const f:Financial={financial_status:x&&[x.growth,x.quarter,x.op,x.cfo].every(finite)?'ok':'incomplete_financial_fields',revenue_growth:x?.growth??null,quarterly_growth:x?.quarter??null,operating_margin:finite(x?.op)?x!.op:null,cfo_margin:finite(x?.cfo)?x!.cfo:null,revenue_ttm:x?.revenue??null,latest_period:last?.date??null,financial_age_days:last?days(asof,last.date):null,prior_release_growth:prior?.growth??null,prior_release_margin:finite(prior?.op)?prior!.op:null,fundamental_release_key:null,financial_event_date:null,date_basis:'啟用後實際首次觀測時間，非回填歷史公告日'};
 f.fundamental_release_key=[f.latest_period,f.revenue_growth,f.operating_margin,f.cfo_margin].join('|');return f;
}
export async function readMacroVintage(series:typeof SERIES[number],vintage:string,diagnostic?:Diagnostic){
 const url=`https://alfred.stlouisfed.org/graph/alfredgraph.csv?id=${series}&vintage_date=${vintage}&cosd=2019-01-01`;
 const response=await monitoredFetch(url,{headers:{'User-Agent':'GrowthObservatory research'},signal:AbortSignal.timeout(18000)},diagnostic);
 if(!response.ok)throw new Error(series+' 總經來源 HTTP '+response.status);
 return response.text();
}
export async function refreshMacro(cutoff:string,supplied?:MacroSeriesInput,market:Market='US',allowUnavailable=false,diagnostic?:Diagnostic,liveResearch=false):Promise<Macro>{
 const asof=liveResearch?liveMacroVintage(cutoff):macroCutoff(cutoff),cpiVintage=latestCpiVintage(asof,cutoff,market==='US');
 try{
  // An older transport payload cannot override a fresh request for this close.
  let raw:Record<string,string>,transportError:Error|undefined;
  if(supplied?.vintageDate===asof&&(supplied.cpiVintageDate??asof)===cpiVintage){
   raw=supplied.series;
  }else{
   const results=await Promise.allSettled(SERIES.map(async series=>
    [series,await readMacroVintage(series,series==='CPIAUCSL'?cpiVintage:asof,diagnostic)] as const));
   const rejected=results.filter(r=>r.status==='rejected');
   if(rejected.length){
    transportError=new Error(rejected.map(r=>String(r.reason)).join('；'));
    if(!allowUnavailable)throw transportError;
   }
   raw=Object.fromEntries(results.flatMap(r=>r.status==='fulfilled'?[r.value]:[]));
  }
  if(transportError)return unavailableMacro(cutoff,asof,raw,transportError,new Date(),cpiVintage,liveResearch);
  try{return scoreMacro(cutoff,asof,raw,new Date(),cpiVintage,liveResearch);}
  catch(error){return unavailableMacro(cutoff,asof,raw,error,new Date(),cpiVintage,liveResearch);}
 }catch(error){throw Object.assign(error instanceof Error?error:new Error(String(error)),{requiredMacroVintageDate:asof,requiredCpiVintageDate:cpiVintage,marketCloseDate:cutoff});}
}
export interface RefreshContext{market:Market;cutoff:string;benchmarks:Record<string,Bar[]>;marketDates?:string[];macro:Macro;createdAt:string;liveFinancial?:boolean;}
export async function makeContext(market:Market,supplied?:MacroSeriesInput,allowMacroUnavailable=false,diagnostic?:(type:string,symbol:string|null)=>Diagnostic,liveResearch=false):Promise<RefreshContext>{
 const closed=latestClosedDate(market);const benchmarks:Record<string,Bar[]>={};let cutoff=closed,marketDates:string[]|undefined;
 if(market==='US'){for(const name of ['QQQ','SOXX','IGV'])benchmarks[name]=await yahoo(name,'US',closed,diagnostic?.('benchmark',name));cutoff=benchmarks.QQQ.at(-1)!.date;}
 else{const b=await taiwanBenchmark(closed,diagnostic?.('benchmark','0052'));benchmarks['0052']=b.bars;marketDates=b.dates;cutoff=b.dates.at(-1)!;}
 if(!cutoff||days(closed,cutoff)>5)throw new Error('市場交易日曆或基準行情過期');
 const macro=await refreshMacro(cutoff,supplied,market,allowMacroUnavailable,diagnostic?.('macro',null),liveResearch);return{market,cutoff,benchmarks,marketDates,macro,createdAt:new Date().toISOString()};
}
export function priceFeatures(bars:Bar[],benchmark:Bar[]){
 const bmap=new Map(benchmark.map(b=>[b.date,b.adjClose]));const ref=(date:string)=>benchmark.filter(b=>b.date<=date).at(-1)?.adjClose??NaN;
 const tail=bars.slice(-126),p=bars.at(-1)!,previous=bars.at(-64)!;
 const benchmarkReturn=ref(p.date)/ref(previous.date)-1;
 return{history_sessions:bars.length,dollar_volume:mean(bars.slice(-20).map(b=>b.close*b.volume)),drawdown_126:p.adjClose/Math.max(...tail.map(b=>b.adjClose))-1,relative_63:p.adjClose/previous.adjClose-1-benchmarkReturn};
}
const confirmedMarketEvents:Record<string,{effectiveDate:string;lastTradeDate:string;lastClose:number;summary:string;source:string}> = {
 'US:ROKU':{effectiveDate:'2026-11-09',lastTradeDate:'2026-11-06',lastClose:160.52,
  summary:'併購完成，2026-11-09 起停止交易。原持股需按券商確認的現金及換股交割處理。',
  source:'https://www.sec.gov/Archives/edgar/data/1428439/000119312526451874/d181620d8k.htm'}
};

export function confirmedInactive(instrument:Instrument,cutoff:string):Instrument|null{
 const event=confirmedMarketEvents[instrument.key];
 if(!event||cutoff<event.effectiveDate)return null;
 const {effectiveDate,lastTradeDate,lastClose,summary,source}=event;
 return {...instrument,priceDate:lastTradeDate,close:lastClose,integrity:true,sourceError:null,rankScore:null,
  priceSource:'Yahoo／FinMind 最後成交核對',sourceWarning:summary,marketEvent:{effectiveDate,summary,source}};
}

export async function refreshInstrument(old:Instrument,context:RefreshContext,reuseFinancial=false,cachedBars:Bar[]=[],diagnostic?:(type:string)=>Diagnostic,retainQuoteOnFinancialError=false):Promise<Instrument & {_bars?:Bar[],_financialError?:string}>{
 const inactive=confirmedInactive(old,context.cutoff);if(inactive)return inactive;
 if(context.cutoff<old.priceDate)throw new Error(`更新截止日${context.cutoff}落後既有收盤${old.priceDate}，拒絕覆寫較新的資料`);
 const sameQuote=sameCloseReusable(old,context.cutoff)&&!(old.market==='US'&&context.liveFinancial&&old.financial.date_basis!=='LIVE_OBSERVED_SEC');
 // Quote reuse must not bypass a changed Taiwan financial version.
 if(sameQuote&&(old.market!=='TW'||reuseFinancial))return{...old,sourceError:null,lastAttemptAt:new Date().toISOString(),sourceWarning:old.sourceError?`保留同一收盤日已成功驗證快照；前次重抓異常：${old.sourceError}`:old.sourceWarning,priceValidation:{cutoff:context.cutoff,validatedAt:old.priceValidation?.validatedAt||old.observedAt,mode:'same_close_snapshot'}};
 let bars:Bar[]=sameQuote&&cachedBars.length?requireClose(validateBars(cachedBars).bars,context.cutoff):[],priceSource=sameQuote?old.priceSource||'已驗證收盤快取':'Yahoo',primaryError='';
 if(!bars.length)try{bars=await yahoo(old.ticker,old.market,context.cutoff,diagnostic?.('quote'));}catch(e){primaryError=e instanceof Error?e.message:String(e);}
 if(primaryError||bars.at(-1)?.date!==context.cutoff){
  primaryError=primaryError||`主來源最後完整日期${bars.at(-1)?.date||'無'}，目標${context.cutoff}`;
  try{
   const start=iso(ms(context.cutoff)-850*dayms);
   if(old.market==='US'){
    const raw=await finmind('USStockPrice',old.symbol,start,context.cutoff,diagnostic?.('quote'));
    bars=raw.filter(r=>r.date<=context.cutoff).map(r=>({date:r.date,time:ms(r.date),open:Number(r.Open),close:Number(r.Close),high:Number(r.High),low:Number(r.Low),volume:Number(r.Volume),adjClose:Number(r.Adj_Close),adjOpen:Number(r.Open)*Number(r.Adj_Close)/Number(r.Close)}));
    bars=requireClose(validateBars(bars).bars,context.cutoff);priceSource='FinMind USStockPrice';
   }else{
    const history=bars.length?bars:cachedBars;
    const last=history.at(-1);if(!last)throw new Error('尚無已驗證歷史可供備援銜接');
    const [raw,actions]=await finishRequests([finmind('TaiwanStockPrice',old.symbol,last.date,context.cutoff,diagnostic?.('quote')),finmind('TaiwanStockDividendResult',old.symbol,last.date,context.cutoff,diagnostic?.('quote'))] as const);
    bars=backfillTaiwan(history,raw,actions,context.cutoff);priceSource='Yahoo歷史＋FinMind已核對收盤';
   }
  }catch(e){throw new Error(`${primaryError}；備援未通過：${e instanceof Error?e.message:String(e)}`);}
 }
 if(context.marketDates){const valid=new Set(context.marketDates);bars=bars.filter(b=>valid.has(b.date));}
 const validated=validateBars(bars);bars=requireClose(validated.bars,context.cutoff);
 for(const bar of bars.filter(b=>b.verifiedBounds))validated.warnings.push(`${bar.date} 日線高低價已由同來源完整盤中行情核對`);
 let financial:Financial={...old.financial};
 let entryGate=old.three_report_entry;
 let financialError:string|undefined;
 let financialAudit:ReturnType<typeof captureFinMindIncome>|undefined;
 if(!reuseFinancial){
  try{
  if(old.market==='US'){
   const payload=await readJSON(`https://data.sec.gov/api/xbrl/companyfacts/CIK${String(old.cik).padStart(10,'0')}.json`,{'User-Agent':'GrowthObservatory/1.0 personal financial research'},diagnostic?.('financial'));
   const asof=context.liveFinancial?iso(ms(new Intl.DateTimeFormat('en-CA',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date()))+2*dayms):bars.at(-1)!.date;
   const nextFinancial=secFinancial(payload,asof);
   entryGate=secThreeReportEntry(payload,asof,nextFinancial.latest_period);
   financial=nextFinancial;
  }
  else{
   const start=iso(ms(context.cutoff)-1400*dayms);
   const [income,cash]=await finishRequests([finmind('TaiwanStockFinancialStatements',old.symbol,start,context.cutoff,diagnostic?.('financial')),finmind('TaiwanStockCashFlowsStatement',old.symbol,start,context.cutoff,diagnostic?.('financial'))] as const);
   financialAudit=captureFinMindIncome(income,old.symbol,new Date().toISOString());
   const nextFinancial=twFinancial(income,cash,bars.at(-1)!.date);
   entryGate=threeReportMetrics(financialAudit.quarters,nextFinancial.latest_period);
   financial=nextFinancial;
  }
  }catch(error){
   const message='財報來源：'+(error instanceof Error?error.message:String(error));
   if(!retainQuoteOnFinancialError)throw Object.assign(new Error(message),{dataType:'financial'});
   financialError=message;
  }
 }
 if(old.market==='US'&&context.liveFinancial)financial.date_basis='LIVE_OBSERVED_SEC';
 if(old.market==='TW'&&old.financial.filingEvidence?.releaseKey===financial.fundamental_release_key)
  financial.filingEvidence=old.financial.filingEvidence;
 const same=financial.latest_period===old.financial.latest_period&&['revenue_growth','operating_margin','cfo_margin'].every(k=>{const a=(financial as any)[k],b=(old.financial as any)[k];return a===b||(finite(a)&&finite(b)&&Math.abs(a-b)<1e-9);});
 if(old.market==='US'){financial.prior_release_growth=same?old.financial.prior_release_growth:old.financial.revenue_growth;financial.prior_release_margin=same?old.financial.prior_release_margin:old.financial.operating_margin;}
 financial.financial_age_days=financial.latest_period?days(bars.at(-1)!.date,financial.latest_period):null;
 const features:{[key:string]:any}=priceFeatures(bars,context.benchmarks[old.benchmark]||context.benchmarks[old.market==='US'?'QQQ':'0052']);
 if(old.market==='US'){features.market_cap_estimate=finite(financial.shares)?financial.shares*bars.at(-1)!.close:null;features.price_sales=finite(features.market_cap_estimate)&&financial.revenue_ttm?features.market_cap_estimate/financial.revenue_ttm:null;}
 const stamp=new Date().toISOString();
 const result={...old,priceDate:bars.at(-1)!.date,close:bars.at(-1)!.close,history:bars.slice(-90).map(b=>({date:b.date,close:b.adjClose})),features:features as any,financial,three_report_entry:entryGate,observedAt:stamp,financialObservedAt:reuseFinancial||financialError?old.financialObservedAt:stamp,sourceError:null,integrity:true,priceSource,sourceWarning:[...(primaryError?[`主來源未完整，已由備援核對：${primaryError}`]:[]),...validated.warnings].join('；')||null,lastAttemptAt:stamp,priceValidation:{cutoff:context.cutoff,validatedAt:stamp,mode:priceSource==='Yahoo'?'source_verified':'fallback_verified'},_bars:bars.slice(-320),_financialError:financialError,_financialAudit:financialAudit};
 if(result.priceDate!==context.cutoff)throw new Error(`個股收盤資料尚未到齊：${result.priceDate} / ${context.cutoff}`);
 return result;
}

// Inspect a newly enrolled member without inventing a price or weakening entry rules.
export async function inspectPoolMember(member:any,context:RefreshContext){
 const bars=await yahoo(member.symbol,'US',context.cutoff,undefined,1);
 const at=new Date().toISOString(),last=bars.at(-1)!;
 const quote={priceDate:last.date,close:last.close,history_sessions:bars.length,...(last.closingEvidence?{source:'Yahoo 收盤撮合核對',closingEvidence:last.closingEvidence}:{})};
 let financial:Financial|undefined,entryGate:any,industry:string|undefined;
 try{
 if(member.cik){
  const root=`https://data.sec.gov`;
  const facts=await readJSON(`${root}/api/xbrl/companyfacts/CIK${String(member.cik).padStart(10,'0')}.json`);
  financial=secFinancial(facts,context.cutoff);
  entryGate=secThreeReportEntry(facts,context.cutoff,financial.latest_period);
  if(member.industry)industry=member.industry;
  else{
   const identity=await readJSON(`${root}/submissions/CIK${String(member.cik).padStart(10,'0')}.json`);
   if(Number(identity.cik)!==Number(member.cik))throw Error('SEC 公司身分不符');
   if(identity.sic)industry='sic:'+String(identity.sic);
  }
 }
 }catch(error){throw Object.assign(error as Error,{poolQuote:quote});}
 const reasons:string[]=[];
 if(last.date!==context.cutoff)reasons.push(`最新完整行情 ${last.date}，目標 ${context.cutoff} 尚待補齊`);
 if(context.benchmarks.QQQ.at(-1)?.date!==context.cutoff)reasons.push('QQQ 基準行情尚待補齊');
 if(bars.length<252)reasons.push(`有效行情 ${bars.length} 個交易日，未達原有 252 日門檻`);
 if(!financial?.latest_period||!financial?.max_input_filed)reasons.push('財報期別或可比資料不足');
 if(!industry)reasons.push('官方產業分類待核對');
 if(context.cutoff<member.eligibleAfter)reasons.push('尚未到首次納入後可參與選股的交易日');
 const summary={quote,financialStatus:financial?.financial_status||'missing_sec_identity',
  threeReportStatus:entryGate?.status||'insufficient',industry,reasons,inspectedAt:at};
 if(reasons.length)return {summary,instrument:null};
 const f=financial!;
 const features={...priceFeatures(bars,context.benchmarks.QQQ),
  market_cap_estimate:finite(f.shares)?f.shares*last.close:null,
  price_sales:finite(f.shares)&&f.revenue_ttm?f.shares*last.close/f.revenue_ttm:null};
 const instrument:any={key:'US:'+member.symbol,market:'US',symbol:member.symbol,ticker:member.symbol,
  name:member.name,industry,cik:member.cik,benchmark:'QQQ',currency:'USD',priceDate:last.date,close:last.close,
  history:bars.slice(-90).map(b=>({date:b.date,close:b.adjClose})),financial:f,three_report_entry:entryGate,
  features,rankScore:null,observedAt:at,financialObservedAt:at,sourceQuality:'official_sec_and_yahoo',
  integrity:true,sourceError:null,marketEvent:null,priceSource:'Yahoo',lastAttemptAt:at,
  priceValidation:{cutoff:context.cutoff,validatedAt:at,mode:'source_verified',...(last.closingEvidence?{closingEvidence:last.closingEvidence}:{})}};
 return {summary,instrument};
}
