import {activeResearch} from './active-research.mjs';
// Only prices and missing original weekly macro vintages; never refetch financials.
import {readFile,writeFile,mkdir} from 'node:fs/promises';
import {gzipSync,gunzipSync} from 'node:zlib';
import {yahoo,yahooReference,finmind,readMacroVintage} from './providers.ts';
import {financialVersions} from './financial-versions.mjs';
import {archiveEtf} from './replay-export.mjs';
import {envelope} from './project.mjs';
import {reconcileClose} from './close-agreement.mjs';
import {officialTwseQuote,confirmTaiwanBar} from './tw-official-close.mjs';
import {staleRetainedUSQuote,confirmRetainedUSClose} from './us-retained-close.mjs';
const [input,root,runtimePath,selectedMarkets]=process.argv.slice(2);
const markets=selectedMarkets?JSON.parse(selectedMarkets):['US','TW'];
if(!Array.isArray(markets)||markets.some(m=>!['US','TW'].includes(m)))throw Error('Invalid continuation market selection');
const snapshot=JSON.parse(await readFile(input,'utf8'));
const runtime=runtimePath?JSON.parse(runtimePath.endsWith('.gz')?gunzipSync(await readFile(runtimePath)).toString('utf8'):await readFile(runtimePath,'utf8')):{};
const all=Object.fromEntries(Object.entries(runtime).map(([m,v])=>[m,{...v.bars}]));
const benchmarks={},errors={},quoteEvidence=Object.assign({},...Object.values(runtime).map(v=>v.quoteEvidence||{}));
const {readdir}=await import('node:fs/promises');
let known=[];try{known=(await readdir(root+'/weekly-vintages')).map(s=>s.replace('.json',''));}catch{}
for(const market of markets){
 try {
 const block=snapshot.markets[market], day=block.macro.marketAsOf;
 benchmarks[market]={...runtime[market]?.benchmarks};
 for(const name of market==='US'?['QQQ','SOXX','IGV']:['0052'])if(benchmarks[market][name]?.at(-1)?.date!==day)benchmarks[market][name]=await yahooReference(market==='TW'?'0052.TW':name,market,day);
 if(market==='US'){
  const feedPath=root+'/etf-inputs/'+day+'.json';
  let existing;try{existing=JSON.parse(await readFile(feedPath,'utf8'));}catch{}
  // A sealed successful source stays byte-identical for its published hash receipt.
  if(existing?.status!=='VERIFIED')await archiveEtf(root,{cutoff:day,benchmarks:benchmarks.US,createdAt:snapshot.generatedAt},envelope(snapshot).id,new Set(known));
 }
 all[market]||={};
 const registry=JSON.parse(await readFile(root+'/financial-versions/'+market+'.json','utf8'));
 let priorStocks={},priorInputPath;
 if(market==='TW'){
  const files=(await readdir(root+'/observed-primary-inputs/TW')).filter(f=>/^\d{4}-\d{2}-\d{2}\.json(?:\.gz)?$/.test(f)&&f.slice(0,10)<day).sort();
  const file=files.at(-1);
  if(file){
   priorInputPath='observed-primary-inputs/TW/'+file;
   const raw=await readFile(root+'/'+priorInputPath);
   const prior=JSON.parse(file.endsWith('.gz')?gunzipSync(raw).toString('utf8'):raw.toString('utf8'));
   if(prior.market!=='TW'||prior.cutoff!==file.slice(0,10)||!['POINT_IN_TIME_INPUT_VERIFIED','RESEARCH_VERIFIED'].includes(prior.status))throw Error('Unverified Taiwan prior quote archive');
   priorStocks=prior.stocks;
  }
 }
 for(const stock of block.stocks){
  if(stock.marketEvent||!activeResearch(stock,block.macro))continue;
  registry[stock.symbol]=financialVersions(stock,stock,registry[stock.symbol],day+(market==='TW'?'T13:30:00+08:00':'T16:00:00-05:00'),new Date().toISOString());
 }
 await writeFile(root+'/financial-versions/'+market+'.json',JSON.stringify(registry));
 const active=block.stocks.filter(s=>!s.marketEvent&&activeResearch(s,block.macro));
 for(let n=0;n<active.length;n+=3){
  await Promise.all(active.slice(n,n+3).map(async s=>{
   let bars=runtime[market]?.bars?.[s.symbol];
   if(!bars?.length||bars.at(-1)?.date!==day){
    const previous=bars?.length?bars:priorStocks[s.symbol]?.bars;
    if(market==='TW'&&s.ticker.endsWith('.TW')&&previous?.length&&previous.at(-1).date<day&&s.history?.filter(p=>p.date<day).at(-1)?.date===previous.at(-1).date){
     const result=confirmTaiwanBar(previous,s,await officialTwseQuote(root,day,s.symbol),day);
     bars=result.bars;quoteEvidence[s.symbol]={...result.audit,priorInputPath};
    }else bars=await yahoo(s.ticker,market,day);
   }
   if(market==='US'&&staleRetainedUSQuote(s,block.macro,day)){
    const prices=await finmind('USStockPrice',s.symbol,s.priceDate,day);
    const result=confirmRetainedUSClose(bars,s,prices,day,block.macro);
    all[market][s.symbol]=result.bars;quoteEvidence[s.symbol]=result.audit;
    return;
   }
   if((bars.at(-1)?.date!==day||Math.abs(bars.at(-1).close-s.close)/s.close>.001)&&market==='US'){
    const anchor=bars.filter(b=>b.date<day).at(-1);
    if(!anchor)throw Error('Missing saved price overlap '+s.symbol);
    const prices=await finmind('USStockPrice',s.symbol,anchor.date,day);
    const overlap=prices.find(p=>p.date===anchor.date);
    if(!overlap||!Number.isFinite(Number(overlap.Adj_Close))||Number(overlap.Adj_Close)<=0)throw Error('Missing FinMind overlap '+s.symbol);
    const scale=anchor.adjClose/Number(overlap.Adj_Close);
    bars=[...bars.filter(b=>b.date<=anchor.date),...prices.filter(p=>p.date>anchor.date&&p.date<=day).map(p=>({
     date:p.date,time:Date.parse(p.date),open:Number(p.Open),close:Number(p.Close),volume:Number(p.Volume),
     adjClose:Number(p.Adj_Close)*scale,adjOpen:Number(p.Open)*Number(p.Adj_Close)/Number(p.Close)*scale
    }))];
   }
   if(bars.at(-1)?.date!==day)throw Error('Published price date mismatch '+market+':'+s.symbol);
   try{reconcileClose(bars.at(-1).close,s.close);}catch(error){
    if(market==='TW'&&s.ticker.endsWith('.TW')){
     const result=confirmTaiwanBar(bars,s,await officialTwseQuote(root,day,s.symbol),day);
     bars=result.bars;quoteEvidence[s.symbol]=result.audit;
     reconcileClose(bars.at(-1).close,s.close);
    }else throw Error('Published price mismatch '+market+':'+s.symbol+' '+error.message);
   }
   all[market][s.symbol]=bars;
  }));
 }
 }catch(error){errors[market]=String(error.message||error);}
}
await mkdir(root,{recursive:true});
await writeFile(root+'/continuation-quotes.json',JSON.stringify({bars:all,benchmarks,errors,quoteEvidence}));
await writeFile(root+'/continuation-runtime.json.gz',gzipSync(JSON.stringify(Object.fromEntries(Object.entries(all).map(([market,bars])=>[market,{bars,benchmarks:benchmarks[market]||runtime[market]?.benchmarks||{},quoteEvidence:Object.fromEntries(Object.entries(quoteEvidence).filter(([s,p])=>bars[s]?.at(-1)?.date===p.date))}])))));
if(Object.keys(errors).length)console.error(JSON.stringify({continuationSourceErrors:errors}));
