import sqlite3
from datetime import datetime, timezone
import stage_c3_assessment_service as service


def test_dedicated_calibration_scan_balances_and_rejects_ambiguous(monkeypatch):
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.executescript('CREATE TABLE sessions(id TEXT, survey_id TEXT); CREATE TABLE observations(id INTEGER PRIMARY KEY, kind TEXT, ts TEXT, lat REAL, lon REAL, rssi REAL, snr REAL, payload_hex TEXT, node_id TEXT, session_id TEXT, accuracy REAL);')
    db.executemany('INSERT INTO sessions VALUES (?,?)', [('a','A'),('b','B')])
    stamp = datetime.now(timezone.utc).isoformat()
    keys = ['11'*32, '22'*32]
    monkeypatch.setattr(service.RepeaterMatcher, 'classify', lambda self, payload, lat, lon: {'repeater_key': {'one':keys[0], 'two':keys[1]}.get(payload)})
    for payload in ('one','two','ambiguous'):
        for survey in ('a','b'):
            for i in range(10):
                db.execute('INSERT INTO observations(kind,ts,lat,lon,rssi,payload_hex,session_id,accuracy) VALUES (?,?,?,?,?,?,?,?)', ('packet',stamp,51.5+i*.003,-1.8,-100,payload,survey,5))
    rows, report = service.load_calibration_packets(db,dict(south=51,north=52,west=-2,east=-1),[{'public_key':k} for k in keys],keys)
    assert report['scanned']==60
    assert len(rows)==40
    assert {r['payload_hex'] for r in rows}=={'one','two'}
    assert {r['survey_id'] for r in rows}=={'A','B'}
