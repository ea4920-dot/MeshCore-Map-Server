"""D2-dev.2 synthetic tests; never touch live data or transmit radio packets."""
import sqlite3
from datetime import datetime, timezone

import pytest
from stage_d2_locations import (ensure_schema, validate_confirmation, list_confirmations,
                                save_confirmation, withdraw_confirmation)
from stage_d2_repeater_evidence import assess_repeater_evidence

NOW = datetime.now(timezone.utc)
KEY_A = 'ab12' + '0' * 60
KEY_B = 'ab34' + '1' * 60


def packet(prefix='ab12', width=2):
    return bytes([1, (width - 1) * 64 + 1]).hex() + prefix + 'ff'


def location(key=KEY_A, **overrides):
    data = {'public_key': key, 'lat': 51.55, 'lon': -1.77,
            'height_min_m': 5, 'height_max_m': 8}
    data.update(overrides)
    return data


def test_location_schema_is_additive_and_reentrant(tmp_path):
    path = tmp_path / 'db.sqlite'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE repeaters(public_key TEXT PRIMARY KEY,name TEXT,lat REAL,lon REAL)')
        db.execute('INSERT INTO repeaters VALUES (?,?,?,?)', (KEY_A, 'A', 51.5, -1.7))
        ensure_schema(db)
        ensure_schema(db)
        save_confirmation(db, validate_confirmation(location()))
        assert db.execute('SELECT lat,lon FROM repeaters').fetchone() == (51.5, -1.7)
    with sqlite3.connect(path) as db:
        assert list_confirmations(db)[KEY_A]['lat'] == 51.55
        assert db.execute('SELECT COUNT(*) FROM d2_confirmed_locations').fetchone()[0] == 1


def test_correction_keeps_first_confirmation_date_and_withdraws():
    with sqlite3.connect(':memory:') as db:
        ensure_schema(db)
        save_confirmation(db, validate_confirmation(location()))
        first = list_confirmations(db)[KEY_A]
        save_confirmation(db, validate_confirmation(location(lat=51.56, height_min_m=10, height_max_m=12)))
        corrected = list_confirmations(db)[KEY_A]
        assert corrected['confirmed_at'] == first['confirmed_at']
        assert corrected['lat'] == 51.56
        assert corrected['height_max_m'] == 12
        assert withdraw_confirmation(db, KEY_A)
        assert not withdraw_confirmation(db, KEY_A)
        assert list_confirmations(db) == {}


@pytest.mark.parametrize('change', [
    {'lat': '51.5'}, {'lat': True}, {'lat': 91}, {'lon': -181},
    {'height_min_m': -1}, {'height_max_m': 101},
    {'height_min_m': 9, 'height_max_m': 8},
    {'height_min_m': float('nan')}, {'height_max_m': float('inf')},
    {'public_key': 'ab12'}, {'public_key': KEY_A.upper()},
    {'extra': 'unexpected'},
])
def test_invalid_confirmation_rejected(change):
    with pytest.raises(ValueError):
        validate_confirmation(location(**change))


def test_old_schema_audit_fails_with_helpful_message():
    with sqlite3.connect(':memory:') as db:
        db.executescript('''CREATE TABLE sessions(id TEXT PRIMARY KEY);
                            CREATE TABLE repeaters(public_key TEXT PRIMARY KEY,name TEXT);
                            CREATE TABLE observations(id INTEGER PRIMARY KEY,session_id TEXT,kind TEXT,ts TEXT,payload_hex TEXT);''')
        with pytest.raises(ValueError, match='database COPY'):
            assess_repeater_evidence(db)


@pytest.fixture
def server(tmp_path, monkeypatch):
    pytest.importorskip('flask')
    import app
    monkeypatch.setattr(app, 'DB', tmp_path / 'wardriver.sqlite')
    monkeypatch.setattr(app, 'TOKEN', 'd2-test-token')
    app.init()
    with app.connect() as db:
        db.execute('INSERT INTO repeaters(public_key,name,lat,lon) VALUES(?,?,?,?)',
                   (KEY_A, 'A', 51.5, -1.7))
        db.execute('INSERT INTO repeaters(public_key,name,lat,lon) VALUES(?,?,?,?)',
                   (KEY_B, 'B', 51.6, -1.8))
    return app


def auth():
    return {'Authorization': 'Bearer d2-test-token'}


def seed(server, key=KEY_A, survey='a', index=0, sid=None, payload=None):
    sid = sid or survey
    with server.connect() as db:
        db.execute('''INSERT INTO sessions(id,created_at,source,packets,track,survey_id,segment_index)
                      VALUES (?,?,?,?,?,?,?)''', (sid, NOW.isoformat(), 'test', 1, 0, survey, index))
        db.execute('''INSERT INTO observations(session_id,kind,ts,payload_hex)
                      VALUES (?,?,?,?)''', (sid, 'packet', NOW.isoformat(), payload or packet()))


def test_api_requires_token_and_qualifying_evidence(server):
    client = server.app.test_client()
    assert client.post('/api/d2/location-candidates', json={}).status_code == 401
    assert client.post('/api/d2/locations/confirm', json=location()).status_code == 401
    assert client.post('/api/d2/locations/withdraw', json={'public_key': KEY_A}).status_code == 401
    assert client.post('/api/d2/locations/confirm', json=location(), headers=auth()).status_code == 409
    seed(server, survey='first')
    assert client.post('/api/d2/locations/confirm', json=location(), headers=auth()).status_code == 409
    seed(server, survey='second')
    response = client.post('/api/d2/location-candidates', json={}, headers=auth())
    assert response.status_code == 200
    assert response.get_json()['summary']['eligible_repeaters'] == 1
    assert client.post('/api/d2/locations/confirm', json=location(), headers=auth()).status_code == 200
    with server.connect() as db:
        assert tuple(db.execute('SELECT lat,lon FROM repeaters WHERE public_key=?', (KEY_A,)).fetchone()) == (51.5, -1.7)
    response = client.post('/api/d2/location-candidates', json={}, headers=auth())
    record = next(r for r in response.get_json()['repeaters'] if r['public_key'] == KEY_A)
    assert record['confirmed_location']['lat'] == 51.55
    assert client.post('/api/d2/locations/confirm', json=location(lat=51.57), headers=auth()).status_code == 200
    assert client.post('/api/d2/locations/withdraw', json={'public_key': KEY_A}, headers=auth()).status_code == 200
    assert client.post('/api/d2/locations/withdraw', json={'public_key': KEY_A}, headers=auth()).status_code == 404


def test_ambiguous_and_legacy_evidence_cannot_confirm(server):
    client = server.app.test_client()
    seed(server, survey='first', payload=packet('ab', width=1))
    seed(server, survey='second', payload=packet('ab', width=1))
    assert client.post('/api/d2/locations/confirm', json=location(), headers=auth()).status_code == 409
    with server.connect() as db:
        db.execute('UPDATE sessions SET survey_id=NULL, segment_index=NULL')
        db.execute('UPDATE observations SET payload_hex=?', (packet(),))
    assert client.post('/api/d2/locations/confirm', json=location(), headers=auth()).status_code == 409


def test_ui_contract_has_no_unprompted_evidence_scan():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / 'templates/index.html').read_text()
    assert 'id="d2LocationsPanel"' not in html
    assert 'id="d2MapPanel"' in html
    assert 'id="d2HeardLayer"' in html
    assert 'id="d2Load"' in html
    assert "el('d2Load').addEventListener('click'" in html
    assert "'/api/d2/locations/confirm'" in html
    assert "'/api/d2/locations/withdraw'" in html
    assert 'localStorage.setItem' not in html[html.index('// D2-dev.3:'):]
