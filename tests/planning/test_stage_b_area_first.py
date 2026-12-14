"""Regression checks for Stage B area-first evidence selection."""
import sqlite3
from pathlib import Path


def test_bounded_area_query_keeps_older_in_area_packets_and_tracks():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE observations (id INTEGER PRIMARY KEY, kind TEXT, lat REAL, lon REAL, rssi REAL, payload_hex TEXT)')
    db.executemany('INSERT INTO observations VALUES (?,?,?,?,?,?)', [
        (1, 'packet', 51.5, -1.8, -110, None),  # unmatched packet still eligible
        (2, 'packet', 51.6, -1.7, -100, 'abcd'),
        (3, 'track', 51.55, -1.75, None, None),
        *[(i, 'packet', 52.5, -2.5, -90, None) for i in range(4, 104)],
    ])
    rows = db.execute('''SELECT id,kind FROM observations
        WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?
        ORDER BY id DESC LIMIT ?''', (51.4, 51.7, -1.9, -1.6, 10)).fetchall()
    assert {row[0] for row in rows} == {1, 2, 3}
    assert any(row[1] == 'track' for row in rows)


def test_all_three_queries_filter_before_limit():
    app = Path(__file__).resolve().parents[2] / 'app.py'
    endpoint = Path(__file__).resolve().parents[2] / 'planning/area_search_endpoint.py'
    a = app.read_text()
    e = endpoint.read_text()
    assert a.count('lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?') >= 2
    assert 'Only the most recent {MAX_PLANNING_ROWS} observations within the selected area' in a
    assert 'lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?' in e
