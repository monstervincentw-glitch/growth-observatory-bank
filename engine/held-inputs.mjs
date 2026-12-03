// Existing financial/macro calculations, without a research pool or ranking.
import {readFile,writeFile} from 'node:fs/promises';
import {secFinancial,twFinancial,refreshMacro} from './providers.ts';
import {fundamentalReasons} from './rules.ts';
const [input,output]=process.argv.slice(2),job=JSON.parse(await readFile(input));
let requests=0,retryAfter=0;
const original=globalThis.fetch;
globalThis.fetch=async(...args)=>{requests++;const r=await original(...args);if(r.status===429){const v=r.headers.get('Retry-After');retryAfter=Math.max(retryAfter,Number(v)||2700);}return r;};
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
await writeFile(output,JSON.stringify({...result,requests,retryAfter}));
