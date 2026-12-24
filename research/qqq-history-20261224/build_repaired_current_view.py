"""Stage-by-stage current input views; all formal/historical gates stay closed."""
from pathlib import Path
import argparse,csv,json,hashlib

ROOT=Path(__file__).resolve().parent

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--phase',required=True);args=parser.parse_args()
    out=ROOT/'results';source=out/'QQQ_101_Current_Data_View_20261224.csv'
    with source.open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
    report=json.loads((out/f'current-financial-repairs-phase-{args.phase}.json').read_bytes())
    repairs=report['repairs']
    for row in rows:
        repair=repairs.get(row['代號'])
        row.update({'本階段同季證據修復':'否','核對股數':'','核對股數日期':'','官方股數為約數':'',
                    '核對營業現金流率':'','證據來源':'','證據SHA256':''})
        if not repair:continue
        f=repair['financial'];state=repair['classification'];e=repair['evidence']
        documents=e.get('documents',[])
        row.update({'本階段同季證據修復':'是','當期必需欄位齊全':'是' if state['fields_complete'] else '否',
                    '當期欄位與期限通過':'是' if state['fields_and_age_ok'] else '否',
                    '當期仍缺欄位':';'.join(state['missing']),'當期選用財報期末':f.get('latest_period',''),
                    '當期財報來源':'當期官方來源核對修復','當期選用最大申報日':f.get('max_input_filed',''),
                    '當期選用股數日期':f.get('shares_date',''),'核對股數':f.get('shares',''),
                    '核對股數日期':f.get('shares_date',''),'官方股數為約數':'是' if f.get('shares_rounded') or e.get('rounded') else '否',
                    '核對營業現金流率':f.get('cfo_margin',''),
                    '證據來源':e.get('source_url',e.get('source_path',';'.join(d['url'] for d in documents))),
                    '證據SHA256':e.get('source_sha256',';'.join(d['sha256'] for d in documents))})
    target=out/f'QQQ_101_Repaired_Data_Stage{args.phase}_20261224.csv'
    with target.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    assert len(rows)==101 and len({r['代號'] for r in rows})==101
    assert all(r['正式進場資格由本輪核准']=='否' and r['歷史事件由本輪更新']=='否' for r in rows)
    summary={'phase':args.phase,'rows':101,'current_fields_and_age_ok':sum(r['當期欄位與期限通過']=='是' for r in rows),
             'same_period_repairs':sorted(repairs),'quote_sources':sum(r['指定收盤行情已有保存來源']=='是' for r in rows),
             'formal_admission_changed':False,'historical_events_changed':False,'performance_emitted':False,
             'csv':target.name,'csv_sha256':hashlib.sha256(target.read_bytes()).hexdigest()}
    (out/f'repaired-view-phase-{args.phase}.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(json.dumps(summary,indent=2))

if __name__=='__main__':main()
