// Eight new public-price requests per phase; successful exact URLs persist
// across phases, and failed attempts are never retried automatically.
import {readFileSync,writeFileSync,mkdirSync,renameSync,existsSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {gzipSync,gunzipSync} from 'node:zlib';
import {join} from 'node:path';
const [, ,input,root]=process.argv;
const phase=Number(process.env.US_RECOVERY_PHASE);
if(!Number.isInteger(phase)||phase<1||phase>12)throw Error('Invalid bounded US recovery phase');
if(JSON.parse(process.argv[5]||'null')?.join(',')!=='US')throw Error('US-only recovery requires explicit market scope');
const cache=join(root,'us-continuation-recovery');mkdirSync(cache,{recursive:true});
const ledgerPath=join(cache,'request-log.json');
const ledger=existsSync(ledgerPath)?JSON.parse(readFileSync(ledgerPath)): {schema:1,requestBudgetPerPhase:8,totalRequestBudget:96,requests:[],phases:[]};
if(ledger.requests.length>96)throw Error('Invalid saved request budget');
const current={phase,startedAt:new Date().toISOString(),networkRequests:0,cacheHits:0};ledger.phases.push(current);
const checkpoint=()=>{const temporary=ledgerPath+'.tmp';writeFileSync(temporary,JSON.stringify(ledger,null,2)+'\n');renameSync(temporary,ledgerPath);};
checkpoint();const original=globalThis.fetch;
globalThis.fetch=async(address,options={})=>{
 const url=String(address),parsed=new URL(url);
 if(!['query1.finance.yahoo.com','api.finmindtrade.com'].includes(parsed.hostname)||
    parsed.protocol!=='https:'||(options.method&&options.method!=='GET')||options.headers?.Authorization||parsed.searchParams.has('token'))
  throw Error('US_RECOVERY_UNAPPROVED_SOURCE');
 const key=createHash('sha256').update(url).digest('hex'),file=join(cache,key+'.json.gz');
 const prior=ledger.requests.find(r=>r.key===key);
 if(prior){
  if(prior.status!=='SUCCESS')throw Error('US_RECOVERY_PREVIOUS_ATTEMPT_NOT_RETRIED');
  const raw=gunzipSync(readFileSync(file));if(createHash('sha256').update(raw).digest('hex')!==prior.sha256)throw Error('US_RECOVERY_CACHE_HASH_MISMATCH');
  current.cacheHits++;checkpoint();return new Response(raw,{status:200,headers:{'Content-Type':'application/json'}});
 }
 if(ledger.requests.some(r=>r.status==='FAILED'))throw Error('US_RECOVERY_SOURCE_FAILED_STOP');
 if(current.networkRequests>=8||ledger.requests.length>=96)throw Error('US_RECOVERY_BATCH_BUDGET');
 const request={key,url,phase,status:'STARTED_NO_AUTOMATIC_RETRY',startedAt:new Date().toISOString()};
 ledger.requests.push(request);current.networkRequests++;checkpoint();
 try{
  const response=await original(address,options),raw=Buffer.from(await response.arrayBuffer());
  if(raw.length>20_000_000)throw Error('Public price response exceeds size limit');
  writeFileSync(file,gzipSync(raw,{mtime:0}));request.sha256=createHash('sha256').update(raw).digest('hex');request.bytes=raw.length;request.httpStatus=response.status;
  const body=JSON.parse(raw);
  if(!response.ok||parsed.hostname==='api.finmindtrade.com'&&body.status!==200||body.chart?.error)
   throw Error('Source response rejected '+response.status+' / '+String(body.status??body.chart?.error?.code??''));
  request.status='SUCCESS';checkpoint();return new Response(raw,{status:200,headers:{'Content-Type':'application/json'}});
 }catch(error){request.status='FAILED';request.error=String(error.message||error).slice(0,300);checkpoint();throw error;}
};
try{await import('./continuation-quotes.mjs');}
finally{current.finishedAt=new Date().toISOString();checkpoint();}
