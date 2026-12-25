// Public research follows QQQ only. Personal held names use the private worker.
export function activeResearch(stock,macro){
 const pool=macro?.researchPool;
 return stock.market!=='US'||pool?.selectionPolicy!=='qqq-current-v1'||pool.latestQQQSymbols.includes(stock.symbol);
}
export function archiveOutside(stock,macro){
 return {...stock,integrity:false,sourceError:'ARCHIVED_OUTSIDE_QQQ: 已停止研究更新；私人持股另行監控',researchRank:null};
}
