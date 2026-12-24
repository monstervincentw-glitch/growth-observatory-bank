import {readFile,writeFile} from 'node:fs/promises';
import {evaluate,rankInstruments} from './rules.ts';
import {validateResearch} from '../shared/research-validator.mjs';
import {envelope} from './project.mjs';
export function reselect(snapshot,at=new Date().toISOString()){
 const result=structuredClone(snapshot),block=result.markets.US,day=block.macro.marketAsOf;
 const ordered=rankInstruments(block.stocks,block.macro,day).filter(s=>s.rankScore!==null)
  .sort((a,b)=>b.rankScore-a.rankScore||a.key.localeCompare(b.key));
 const ranks=new Map(ordered.map((s,i)=>[s.key,{rank:i+1,score:s.rankScore,detail:s.rankDetail,date:day,archived:false,divergence:evaluate(s,block.macro).divergence}]));
 block.stocks=block.stocks.map(s=>({...s,evaluation:evaluate(s,block.macro),researchRank:ranks.get(s.key)||null}));
 block.macro.researchPool.selectionRecalculatedAt=at;
 result.generatedAt=at;
 validateResearch(result);
 return result;
}
if(process.argv[1]&&new URL(import.meta.url).pathname===process.argv[1]){
 const [input,output]=process.argv.slice(2),value=JSON.parse(await readFile(input));
 const snapshot=reselect(value.snapshot||value);
 const packed=envelope(snapshot);
 await writeFile(output,JSON.stringify({snapshot,rows:packed.rows,batch:packed.id,checksum:packed.checksum})+'\n');
}
