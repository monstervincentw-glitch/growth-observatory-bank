// Same-instance reuse between held-only and bank workers. Files never leave /tmp.
import {readFile,writeFile,mkdir,rename} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
export function installSourceCache(){
 if(globalThis.__sourceCacheMetrics)return globalThis.__sourceCacheMetrics;
 const metrics={networkRequests:0,cacheHits:0,retryAfter:0,providerCooldowns:{}};globalThis.__sourceCacheMetrics=metrics;
 const original=globalThis.fetch,root=join(tmpdir(),'growth-source-cache'),scope=process.env.PUBLIC_INPUT_CACHE_SCOPE;
 const path=k=>join(root,createHash('sha256').update(k).digest('hex')+'.json');
 const read=async p=>{try{return JSON.parse(await readFile(p,'utf8'));}catch{return null;}};
 const save=async(p,v)=>{await mkdir(root,{recursive:true,mode:0o700});const t=p+'.'+process.pid+'.tmp';await writeFile(t,JSON.stringify(v),{mode:0o600});await rename(t,p);};
 const softSave=async(p,v)=>{try{await save(p,v);}catch{}};
 metrics.restore=async values=>{
  for(const [host,until] of Object.entries(values||{})){
   if(!Number.isFinite(until)||until<=Date.now()/1000)continue;
   const cp=path('cooldown\n'+host),old=await read(cp),end=Math.max(until,old?.until||0);
   await softSave(cp,{until:end});metrics.providerCooldowns[host]=end;
  }
 };
 globalThis.fetch=async(url,options={})=>{
  const address=String(url),eligible=scope&&(!options.method||options.method==='GET')&&!options.headers?.Authorization;
  const cached=eligible?await read(path(scope+'\n'+address)):null;
  if(cached?.expires>Date.now()/1000){metrics.cacheHits++;return new Response(cached.body,{status:cached.status,headers:cached.headers});}
  const cp=path('cooldown\n'+new URL(address).hostname),blocked=await read(cp);
  if(blocked?.until>Date.now()/1000){const delay=Math.ceil(blocked.until-Date.now()/1000);metrics.providerCooldowns[new URL(address).hostname]=blocked.until;metrics.retryAfter=Math.max(metrics.retryAfter,delay);return new Response('',{status:429,headers:{'Retry-After':String(delay)}});}
  metrics.networkRequests++;const response=await original(url,options);
  const finmind=new URL(address).hostname==='api.finmindtrade.com';
  let quota=finmind&&response.status===402;
  if(finmind&&response.ok){try{const data=await response.clone().json();quota=[402,429].includes(Number(data?.status));}catch{}}
  if([429,403].includes(response.status)||quota){
   const raw=response.headers.get('Retry-After'),seconds=Number(raw),delay=Math.max(response.status===403?21600:quota?3600:900,Number.isFinite(seconds)&&seconds>0?seconds:(Date.parse(raw)-Date.now())/1000||2700);
   const until=Date.now()/1000+delay;metrics.providerCooldowns[new URL(address).hostname]=until;
   metrics.retryAfter=Math.max(metrics.retryAfter,delay);await softSave(cp,{until});
  }
  if(eligible&&response.ok&&!quota){const body=await response.clone().text();if(body.length<=20000000)await softSave(path(scope+'\n'+address),{expires:Date.now()/1000+3600,status:response.status,body,headers:{'content-type':response.headers.get('content-type')||'text/plain'}});}
  return response;
 };
 return metrics;
}
