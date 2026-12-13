import sqlite3
import json

conn = sqlite3.connect('backend/data/warehouse.db')
conn.row_factory = sqlite3.Row

for cid in ['corr-5162f404e092', 'corr-12093d8ea920']:
    print('==============================')
    print('CORRELATION:', cid)
    print('==============================')
    rows = conn.execute('SELECT * FROM sys_audit WHERE correlation_id=? ORDER BY audit_id ASC', (cid,)).fetchall()
    for r in rows:
        print(f"{r['audit_id']} | {r['ts']} | {r['actor']} | {r['event_type']} | {r['entity_ref']}")
        try:
            d = json.loads(r['detail_json'])
            print('   DETAIL:', json.dumps(d))
        except:
            print('   DETAIL:', r['detail_json'])

conn.close()
