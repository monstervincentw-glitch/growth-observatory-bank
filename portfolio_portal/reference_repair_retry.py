"""One bounded retry after the exact 12/24 reference repair; no quota reset."""
import hashlib,json
from pathlib import Path
KEY='referenceCloseRepair20261225'
def authorize_retry(state,market,day,error,at,evidence_path):
 if market!='US' or day!='2026-12-24' or state.get('attempts')!=3 or state.get(KEY):return False
 if not any(t in error for t in ['日線開收盤與完整盤中行情未能吻合','來源HTTP 402: api.finmindtrade.com']):return False
 book=json.loads(Path(evidence_path).read_text());proof=book.get('IGV',{}).get(day)
 if not proof or hashlib.sha256(proof['raw'].encode()).hexdigest()!=proof['sha256']:return False
 data=json.loads(proof['raw'])
 if data.get('status')!=200 or len(data.get('data',[]))!=1:return False
 r=data['data'][0]
 if r.get('stock_id')!='IGV' or r.get('date')!=day:return False
 state[KEY]={'at':at,'previousAttempts':3,'evidenceSHA256':proof['sha256'],'maximumAdditionalAttempts':1}
 state['nextRetry']=0
 return True
