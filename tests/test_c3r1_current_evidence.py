"""C3-R1 current evidence and read-only bounded sampling regression tests."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import sqlite3
import pytest

from stage_c3_current_evidence import load_bounded_observations, filter_current_evidence

NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)
BOUNDS = {'south':51.50,'north':51.60,'west':-1.85,'east':-1.70}

def packet(session, days, rssi, lat=51.55, lon=-1.77, snr=7):
    return dict(kind='packet',session_id=session,ts=(NOW+timedelta(days=days)).isoformat(),
                lat=lat,lon=lon,rssi=rssi,snr=snr,payload_hex=None,node_id=None)

def test_recent_repeated_strong_reception_supersedes_historical_weak():
    rows = [packet('old1',-140,-120),packet('old2',-130,-117),
            packet('new1',-5,-83),packet('new1',-5,-86),packet('new2',-4,-84)]
    current, diag=filter_current_evidence(rows,BOUNDS,now=NOW.timestamp())
    assert diag['current_strong_cells']==1
    assert diag['current_weak_cells']==0
    assert len(current)==2
    assert all(r['rssi'] > -100 for r in current)

def test_single_new_packet_does_not_confirm_improvement():
    rows=[packet('old1',-100,-120),packet('old2',-90,-121),packet('new',-1,-83)]
    current,diag=filter_current_evidence(rows,BOUNDS,now=NOW.timestamp())
    assert current == []
    assert diag['insufficient_recent_cells']==1

def test_current_deterioration_is_not_masked_by_old_good_signal():
    rows=[packet('old1',-140,-82),packet('old2',-130,-85),
          packet('new1',-4,-118,snr=-7),packet('new1',-4,-119,snr=-8),packet('new2',-3,-120,snr=-8)]
    current,diag=filter_current_evidence(rows,BOUNDS,now=NOW.timestamp())
    assert diag['current_weak_cells']==1
    assert len(current)==2

def test_low_rssi_with_clear_snr_is_not_weak_but_rssi_decides_without_snr():
    clear=[packet('a',-4,-116),packet('a',-4,-117),packet('b',-3,-116)]
    assert filter_current_evidence(clear,BOUNDS,now=NOW.timestamp())[1]['current_strong_cells']==1
    unknown=[dict(row,snr=None) for row in clear]
    assert filter_current_evidence(unknown,BOUNDS,now=NOW.timestamp())[1]['current_weak_cells']==1

def test_stale_only_and_untimed_rows_do_not_rank():
    rows=[packet('old1',-400,-121),packet('old2',-390,-122),
          dict(packet('bad',-1,-115),ts='not-a-date')]
    current,diag=filter_current_evidence(rows,BOUNDS,now=NOW.timestamp())
    assert current == []
    assert diag['stale_cells']==1
    assert diag['unknown_time_or_track_rows_excluded']==1

def test_bounded_sample_and_no_writes(tmp_path):
    path=tmp_path/'survey.sqlite'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE observations (id INTEGER PRIMARY KEY,kind TEXT,ts TEXT,lat REAL,lon REAL,rssi REAL,snr REAL,payload_hex TEXT,node_id TEXT,session_id TEXT)')
        db.executemany('INSERT INTO observations(kind,ts,lat,lon,rssi,snr,session_id) VALUES (?,?,?,?,?,?,?)',
            [('packet',NOW.isoformat(),51.52+(i%100)*0.0006,-1.84+(i%200)*0.0005,-110.,0.,str(i%4)) for i in range(10500)])
    with sqlite3.connect(f'file:{path}?mode=ro',uri=True) as db:
        db.row_factory=sqlite3.Row
        rows,meta=load_bounded_observations(db,BOUNDS,10000)
    assert len(rows)<=10000
    assert meta['sampled'] is True
    assert meta['coverage_completeness']=='partial'
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT COUNT(*) FROM observations').fetchone()[0]==10500

def test_small_dataset_complete(tmp_path):
    path=tmp_path/'survey.sqlite'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE observations (id INTEGER PRIMARY KEY,kind TEXT,ts TEXT,lat REAL,lon REAL,rssi REAL,snr REAL,payload_hex TEXT,node_id TEXT,session_id TEXT)')
        db.execute('INSERT INTO observations(kind,ts,lat,lon,rssi,snr,session_id) VALUES (?,?,?,?,?,?,?)',
                   ('packet',NOW.isoformat(),51.55,-1.77,-112.,-6.,'a'))
    with sqlite3.connect(f'file:{path}?mode=ro',uri=True) as db:
        db.row_factory=sqlite3.Row
        rows,meta=load_bounded_observations(db,BOUNDS,10000)
    assert len(rows)==1 and not meta['sampled']
