"""Refresh the existing VGT Sheet mirrors only after a verified publication."""
import re

BOOK='1I9Alvyhg4UZXi-AdylJN0pjiLHSMzZUleFK0vsXG1K0'
BASE='https://raw.githubusercontent.com/monstervincentw-glitch/growth-observatory-bank/performance-data/etf/'
TABS={'VGT績效':'vgt-performance.csv','VGT交易紀錄':'vgt-trades.csv','VGT每日淨值':'vgt-nav-2006.csv'}

def sync(client, target, get_json):
    manifest=get_json(BASE+'manifest.json')
    batch=manifest.get('batch','');through=manifest.get('through','')
    if not re.fullmatch(r'etf-[0-9a-f]{16}',batch) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',through):
        raise ValueError('VGT publication identity invalid')
    if through<target:
        return {'status':'WAITING_FOR_PERFORMANCE','through':through,'requested':target}
    book=client.open_by_key(BOOK)
    formula=f'=IMPORTDATA("{BASE}vgt-performance.csv?batch={batch}")'
    current=book.values_get("'VGT績效'!A1",params={'valueRenderOption':'FORMULA'}).get('values',[])
    if current!=[[formula]]:
        book.values_batch_update({'valueInputOption':'USER_ENTERED','data':[
            {'range':f"'{tab}'!A1",'values':[[f'=IMPORTDATA("{BASE}{file}?batch={batch}")']]}
            for tab,file in TABS.items()]})
    return {'status':'COMPLETE','through':through,'batch':batch}
