import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {spawnSync} from 'node:child_process';

const moduleUrl=new URL('../engine/source-cache.mjs',import.meta.url).href;
function run(script,root){
  const r=spawnSync(process.execPath,['--input-type=module','-e',script],
    {encoding:'utf8',env:{...process.env,TMPDIR:root,PUBLIC_INPUT_CACHE_SCOPE:'synthetic-quota-test'}});
  assert.equal(r.status,0,r.stderr);
  return JSON.parse(r.stdout);
}
for(const bodyLevel of [false,true])test(`${bodyLevel?'body':'HTTP'} FinMind quota is shared, not cached as success, and survives process/cold restart`,()=>{
  const root=mkdtempSync(join(tmpdir(),'quota-')),cold=mkdtempSync(join(tmpdir(),'quota-cold-'));
  try{
    const result=run(`import {installSourceCache} from ${JSON.stringify(moduleUrl)};
      let calls=0;globalThis.fetch=async()=>{calls++;return new Response(${JSON.stringify(bodyLevel ? JSON.stringify({status:402}) : '{}')},{status:${bodyLevel?200:402},headers:{'Retry-After':'7200'}})};
      const m=installSourceCache();const first=await fetch('https://api.finmindtrade.com/api/v4/data?data_id=A');
      const next=await fetch('https://api.finmindtrade.com/api/v4/data?data_id=A');
      process.stdout.write(JSON.stringify({first:first.status,next:next.status,calls,metrics:m}));`,root);
    assert.equal(result.calls,1);assert.equal(result.next,429);assert.equal(result.metrics.cacheHits,0);
    assert.ok(result.metrics.providerCooldowns['api.finmindtrade.com']>Date.now()/1000+7000);
    for(const directory of [root,cold]){
      const out=run(`import {installSourceCache} from ${JSON.stringify(moduleUrl)};
        let calls=0;globalThis.fetch=async()=>{calls++;throw Error('should remain deferred')};
        const m=installSourceCache();await m.restore(${JSON.stringify(result.metrics.providerCooldowns)});
        const r=await fetch('https://api.finmindtrade.com/api/v4/data?data_id=B');
        process.stdout.write(JSON.stringify({status:r.status,calls}));`,directory);
      assert.deepEqual(out,{status:429,calls:0});
    }
  }finally{rmSync(root,{recursive:true,force:true});rmSync(cold,{recursive:true,force:true});}
});
