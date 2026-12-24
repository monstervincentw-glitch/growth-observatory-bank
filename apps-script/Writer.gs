const BOOK = '1I9Alvyhg4UZXi-AdylJN0pjiLHSMzZUleFK0vsXG1K0';
const SOURCE = 'https://raw.githubusercontent.com/monstervincentw-glitch/growth-observatory-bank/research-data/release.json';
const SNAPSHOT_ID = 729112601;
const RUNS_ID = 729112602;
const LEGACY = {
  system_status:765102836, macro_latest:1254619511, us_candidates:1194754129,
  tw_candidates:1837593489, backtest_summary:73764994, risk_dashboard:234338810
};
const HEADER = ['batch_id','part','parts','sha256','payload_json'];

function installBankSync() {
  for (const trigger of ScriptApp.getProjectTriggers()) {
    if (trigger.getHandlerFunction() === 'syncBankResearch') ScriptApp.deleteTrigger(trigger);
  }
  ScriptApp.newTrigger('syncBankResearch').timeBased().everyMinutes(5).create();
  syncBankResearch();
}

function syncBankResearch() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(20000)) return;
  try {
    const state=PropertiesService.getScriptProperties();
    if(Number(state.getProperty('STATIC_GITHUB_COOLDOWN_UNTIL')||0)>Date.now()) return;
    // Public static status only: no GitHub REST quota and no market API calls.
    const metaOptions={muteHttpExceptions:true,headers:{}};
    const etag=state.getProperty('RESEARCH_ETAG');
    if(etag)metaOptions.headers['If-None-Match']=etag;
    const metaResponse=UrlFetchApp.fetch(SOURCE.replace('/release.json','/attempt.json')+'?slot='+Math.floor(Date.now()/300000),metaOptions);
    if(metaResponse.getResponseCode()===304) return;
    if([429,403].includes(metaResponse.getResponseCode())){
      state.setProperty('STATIC_GITHUB_COOLDOWN_UNTIL',String(Date.now()+3600000));
      throw new Error('GitHub 靜態來源限流，停止檢查一小時');
    }
    if(metaResponse.getResponseCode()!==200)throw new Error('GitHub 靜態狀態 HTTP '+metaResponse.getResponseCode());
    const latest=JSON.parse(metaResponse.getContentText());
    if(!/^v29-[a-f0-9]{16}$/.test(latest.batch))throw new Error('GitHub 研究批次無效');
    if(state.getProperty('LAST_RESEARCH_BATCH')===latest.batch) return;
    const revision=latest.batch;
    const response = UrlFetchApp.fetch(SOURCE+'?batch='+latest.batch, {muteHttpExceptions:true});
    if (response.getResponseCode() !== 200) throw new Error('研究排程發布來源 HTTP '+response.getResponseCode());
    const release = JSON.parse(response.getContentText());
    const attempt = release.attempt;
    if (!attempt) return;
    const rows = release.rows;
    const batch=rows?.[1]?.[0];
    if(batch!==latest.batch)throw new Error('GitHub 靜態快取尚未一致，等待下次檢查；不寫入 Sheets');
    const verified = verifyEnvelope_(rows);
    const ranges = Sheets.Spreadsheets.Values.batchGet(BOOK,{ranges:['bank_snapshot!A2:E300','bank_runs!A2:A',
      'system_status!A1:C25','macro_latest!A1:J7','us_candidates!A1:U100','tw_candidates!A1:U100',
      'backtest_summary!A1:J100','risk_dashboard!A1:M100'],valueRenderOption:'UNFORMATTED_VALUE'}).valueRanges;
    const existing = ranges[0].values || [];
    const recorded = ranges[1].values || [];
    if(existing[0]?.[0]===batch){
      state.setProperties({LAST_RESEARCH_REVISION:revision,LAST_RESEARCH_BATCH:batch});
      if(metaResponse.getHeaders().ETag)state.setProperty('RESEARCH_ETAG',metaResponse.getHeaders().ETag);return;
    }
    const pending = Object.values(release.attempts || {[attempt.market]:attempt}).filter(a=>a.status==='published' && a.batch===batch && !recorded.some(row=>row[0]===a.at));
    const requests = [];
    if (existing[0]?.[0] !== rows[1][0]) {
      const previous = verifyEnvelope_([HEADER,...existing]);
      for (const market of ['US','TW']) {
        if (verified.markets[market].macro.marketAsOf < previous.markets[market].macro.marketAsOf)
          throw new Error('收盤日期倒退，保留上一次成功快照');
      }
      requests.push({updateCells:{range:{sheetId:SNAPSHOT_ID,startRowIndex:0,endRowIndex:300,startColumnIndex:0,endColumnIndex:5},
        rows:rows.map(cells_),fields:'userEnteredValue'}});
      requests.push(...legacyRequests_(verified,rows[1][0],ranges.slice(2).map(x=>x.values||[])));
    }
    for (const a of pending) requests.push({appendCells:{sheetId:RUNS_ID,rows:[cells_([a.at,a.market,a.status,a.batch,
      a.us_close,a.tw_close,a.updated,a.failed,a.detail])],fields:'userEnteredValue'}});
    if (!requests.length) return;
    Sheets.Spreadsheets.batchUpdate({requests},BOOK);
    state.setProperties({LAST_RESEARCH_REVISION:revision,LAST_RESEARCH_BATCH:batch});
    if(metaResponse.getHeaders().ETag)state.setProperty('RESEARCH_ETAG',metaResponse.getHeaders().ETag);
    console.log(JSON.stringify({at:attempt.at,market:attempt.market,status:attempt.status,batch:attempt.batch}));
  } catch (error) {
    console.error(String(error.message||error));
    throw error;
  } finally {
    lock.releaseLock();
  }
}

function cells_(row) {
  return {values:row.map(value=>value==null?{}:{userEnteredValue:typeof value==='number'?{numberValue:value}:
    typeof value==='boolean'?{boolValue:value}:{stringValue:String(value)}})};
}

function verifyEnvelope_(rows) {
  if (JSON.stringify(rows[0])!==JSON.stringify(HEADER)||rows.length<2||rows.length>300) throw new Error('資料封套錯誤');
  const [batch,,count,hash] = rows[1];
  if (!/^v29-[a-f0-9]{16}$/.test(batch)||count!==rows.length-1||!/^[a-f0-9]{64}$/.test(hash))
    throw new Error('批次識別或資料筆數錯誤');
  const fragments=rows.slice(1).map(([id,index,parts,sha,data],offset)=>{
    if(id!==batch||index!==offset+1||parts!==count||sha!==hash||typeof data!=='string'||data.length>18000)
      throw new Error('混合批次或缺漏分段');
    return data;
  });
  const raw=Utilities.ungzip(Utilities.newBlob(Utilities.base64Decode(fragments.join('')),'application/x-gzip')).getDataAsString('UTF-8');
  const actual=Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256,raw,Utilities.Charset.UTF_8)
    .map(byte=>(byte&255).toString(16).padStart(2,'0')).join('');
  if(actual!==hash)throw new Error('SHA-256 驗證失敗');
  const value=JSON.parse(raw);
  const keys=['generatedAt','historyThrough','jobs','markets','qa','schema','sourceVersion'];
  if(JSON.stringify(Object.keys(value).sort())!==JSON.stringify(keys)||value.schema!==1||
     !validPool_(value.markets.US)||value.markets.TW.stocks.length!==80)
    throw new Error('公開研究欄位或研究池不符');
  return value;
}


function legacyRequests_(snapshot, batch, existing) {
  const [status,macro,us,tw,backtest,risk]=existing;
  if(status[0]?.[0]!=='key'||[macro,us,tw,backtest,risk].some(tab=>tab[0]?.[0]!=='batch_id'))
    throw new Error('既有六個研究分頁欄位不符');
  const compatible='v25-'+batch.split('-')[1].slice(0,12);
  const lookup={batch_id:compatible,site_version:String(snapshot.sourceVersion)};
  // Refresh old compatibility failure fields with this publication.
  lookup.last_attempt_at=snapshot.generatedAt;
  lookup.last_attempt_market='US/TW';
  lookup.last_attempt_state='VERIFIED_SYNC';
  lookup.last_attempt_note='GitHub 研究封套已通過 SHA-256，同步至 Sheets';
  lookup.last_successful_batch=compatible;
  const labels={rates:'利率',conditions:'金融條件',inflation:'通膨'};
  const keys=['growth','acceleration','operating','cashflow','value'];
  const lights=[macro[0]];
  const candidates={US:[us[0]],TW:[tw[0]]};
  for(const market of ['US','TW']){
    const block=snapshot.markets[market], m=block.macro, prefix=market.toLowerCase();
    const ranked=block.stocks.filter(x=>x.researchRank).sort((a,b)=>a.researchRank.rank-b.researchRank.rank);
    lookup[prefix+'_quote_date']=m.marketAsOf;
    lookup[prefix+'_last_success_at']=m.lastMarketPublishedAt;
    lookup[prefix+'_signal_run_at']=block.signalAt;
    lookup[prefix+'_static_valuation_date']=block.marks['2026']?.date??null;
    lookup[prefix+'_candidate_count']=ranked.length;
    for(const key of Object.keys(labels)){
      const n=m.categoryStates[key];
      lights.push([compatible,market,key,labels[key],n===null?'unknown':n?'red':'clear',m.marketAsOf,m.calculatedAt,
        m.decision,...m.scoreRange]);
    }
    for(const stock of ranked){
      const r=stock.researchRank,d=r.detail,f=stock.financial,e=stock.evaluation;
      const points=Object.fromEntries(d.parts.map(p=>[p.key,p.weight*p.percentile*100]));
      candidates[market].push([compatible,r.rank,stock.symbol,stock.name,r.score,...keys.map(key=>points[key]??null),
        stock.priceDate,r.date,d.financialPeriod,d.filingDate,f.revenue_growth,f.quarterly_growth,f.operating_margin,
        f.cfo_margin,e.fundamental,e.filingVerified,(e.reasons||[]).join('；')]);
    }
  }
  const rows=status.map(r=>Object.prototype.hasOwnProperty.call(lookup,r[0])?[r[0],lookup[r[0]],r[2]]:r);
  const replace=(name,rows,max,width,start=0)=>({updateCells:{
    range:{sheetId:LEGACY[name],startRowIndex:start,endRowIndex:max,startColumnIndex:0,endColumnIndex:width},
    rows:rows.map(cells_),fields:'userEnteredValue'}});
  return [
    replace('system_status',rows.slice(2),rows.length,3,2),
    replace('macro_latest',lights,7,10),
    replace('us_candidates',candidates.US,100,21),
    replace('tw_candidates',candidates.TW,100,21),
    replace('backtest_summary',backtest.slice(1).map(()=>[compatible]),backtest.length,1,1),
    replace('risk_dashboard',risk.slice(1).map(()=>[compatible]),risk.length,1,1)
  ];
}

function validPool_(block) {
  const base=["AAOI","AAPL","ACLS","ADBE","ADI","ADSK","AEIS","AKAM","ALGM","AMAT","AMD","AMKR","AMZN","APP","AVGO","BKNG","CDNS","COHU","CRUS","CRWD","CSCO","DBX","DDOG","DIOD","DOCU","DUOL","EBAY","ENPH","ETSY","FIVN","FORM","FSLR","FTNT","GEN","GOOGL","GTM","ICHR","INTC","INTU","KLAC","LCID","LITE","LRCX","LSCC","MCHP","MDB","META","MGNI","MKSI","MPWR","MRVL","MSFT","MU","NTAP","NTNX","NVDA","NXPI","OKTA","ON","PANW","POWI","PTON","PUBM","QCOM","RIVN","RMBS","ROKU","RPD","SEDG","SITM","SLAB","SMCI","SNPS","STX","SWKS","SYNA","TEAM","TENB","TER","TSLA","TTD","TTWO","TXN","VECO","VIAV","WDAY","WDC","ZM","ZS"], symbols=block.stocks.map(s=>s.symbol), pool=block.macro.researchPool;
  if(new Set(symbols).size!==symbols.length)return false;
  if(!pool)return symbols.length===base.length;
  const all=[...base,...pool.members.map(m=>m.symbol)];
  const hash=Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256,JSON.stringify(all.sort()),Utilities.Charset.UTF_8).map(b=>(b&255).toString(16).padStart(2,'0')).join('').slice(0,16);
  return pool.schema===1&&pool.policy==='baseline-plus-qqq-v1'&&new Set(all).size===all.length&&all.length<=1000&&
    pool.version===hash&&base.every(s=>symbols.includes(s))&&symbols.every(s=>all.includes(s))&&
    JSON.stringify(pool.observationSymbols)===JSON.stringify(symbols.sort());
}
