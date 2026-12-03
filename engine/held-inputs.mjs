// Existing financial/macro calculations, without a research pool or ranking.
import {installSourceCache} from './source-cache.mjs';
import {readFile,writeFile} from 'node:fs/promises';
import {secFinancial,twFinancial,refreshMacro} from './providers.ts';
import {fundamentalReasons} from './rules.ts';
const [input,output]=process.argv.slice(2),job=JSON.parse(await readFile(input));
const metrics=installSourceCache();
let result;
try{
 if(job.kind==='macro')result={macro:await refreshMacro(job.day,undefined,job.market,false,undefined,true)};
 else{
  const financial=job.market==='US'?secFinancial(job.facts,job.asof):twFinancial(job.income,job.cash,job.asof);
  if(financial.financial_status!=='ok')throw Error('Incomplete latest financial fields');
  if(job.market==='US')financial.date_basis='LIVE_OBSERVED_SEC';
  result={financial,reasons:fundamentalReasons(financial)};
 }
}catch(error){result={error:String(error.message).slice(0,300)};}
await writeFile(output,JSON.stringify({...result,requests:metrics.networkRequests,retryAfter:metrics.retryAfter,cacheHits:metrics.cacheHits}));
