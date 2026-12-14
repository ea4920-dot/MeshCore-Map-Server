"""D1: optional survey upload metadata and read-only survey-aware C3 evidence.

These tests never use the production database, external network or RF transmissions.
"""
from datetime import datetime, timezone
import sqlite3

import pytest

from stage_c3_current_evidence import filter_current_evidence, load_bounded_observations

NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)
BOUNDS = {'south': 51.5, 'north': 51.6, 'west': -1.85, 'east': -1.7}


def _row(session, survey=None, rssi=-116):
    return {'kind': 'packet', 'session_id': session, 'survey_id': survey,
            'ts': NOW.isoformat(), 'lat': 51.55, 'lon': -1.77,
            'rssi': rssi, 'snr': -7}


def test_two_segments_one_survey_cannot_satisfy_independence():
    rows = [_row('first', 'first'), _row('second', 'first'),
            _row('second', 'first'), _row('first', 'first')]
    filtered, meta = filter_current_evidence(rows, BOUNDS, now=NOW.timestamp())
    assert filtered == []
    assert meta['insufficient_recent_cells'] == 1


def test_two_independent_surveys_qualify_with_per_survey_medians():
    rows = [_row('a', 'a', -120), _row('a-rotated', 'a', -120),
            _row('b', 'b', -114), _row('b', 'b', -114)]
    filtered, meta = filter_current_evidence(rows, BOUNDS, now=NOW.timestamp())
    assert meta['current_weak_cells'] == 1
    assert len(filtered) == 2
    assert {r['session_id'] for r in filtered} == {'d1-survey:a', 'd1-survey:b'}
    assert meta['legacy_session_fallback_rows'] == 0


def test_legacy_session_fallback_is_not_claimed_as_verified():
    rows = [_row('old1'), _row('old1'), _row('old2')]
    filtered, meta = filter_current_evidence(rows, BOUNDS, now=NOW.timestamp())
    assert len(filtered) == 2  # preserves C3-R1 heuristic
    assert meta['legacy_session_fallback_rows'] == 2
    assert 'do not prove independent' in meta['independence_warning']


def test_loader_joins_survey_metadata_when_schema_present(tmp_path):
    path = tmp_path / 'observations.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript('''
            CREATE TABLE sessions(id TEXT PRIMARY KEY, survey_id TEXT);
            CREATE TABLE observations(id INTEGER PRIMARY KEY, kind TEXT, ts TEXT,
                lat REAL, lon REAL, rssi REAL, snr REAL, payload_hex TEXT,
                node_id TEXT, session_id TEXT);
            INSERT INTO sessions VALUES('part1', 'survey-a');
            INSERT INTO sessions VALUES('part2', 'survey-a');
        ''')
        for session in ('part1', 'part2'):
            db.execute('''INSERT INTO observations(kind,ts,lat,lon,rssi,snr,session_id)
                VALUES ('packet',?,51.55,-1.77,-115,-7,?)''', (NOW.isoformat(), session))
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        rows, sampling = load_bounded_observations(db, BOUNDS, 32)
    assert len(rows) == 2 and not sampling['sampled']
    assert {row['survey_id'] for row in rows} == {'survey-a'}


@pytest.fixture
def server(tmp_path, monkeypatch):
    pytest.importorskip('flask')
    import app
    monkeypatch.setattr(app, 'DB', tmp_path / 'wardriver.sqlite')
    monkeypatch.setattr(app, 'TOKEN', 'd1-test-token')
    app.init()
    return app


def _upload(server, sid, **extra):
    payload = {'session_id': sid, 'source': 'WarDriver-v0.7.8.1',
               'packets': [{'timestamp': NOW.isoformat(), 'lat': 51.55,
                            'lon': -1.77, 'rssi': -115, 'snr': -7,
                            'payload_hex': 'aabb'}], 'track': []}
    payload.update(extra)
    return server.app.test_client().post('/api/sessions', json=payload,
                    headers={'Authorization': 'Bearer d1-test-token'})


def test_upload_legacy_and_d1_segments(server):
    assert _upload(server, 'legacy').status_code == 201
    assert _upload(server, 'survey-a', survey_id='survey-a', segment_index=0,
                   antenna_gain_dbi=3).status_code == 201
    assert _upload(server, 'part2', survey_id='survey-a', segment_index=1,
                   antenna_gain_dbi=3).status_code == 201
    assert _upload(server, 'part2', survey_id='survey-a', segment_index=1).get_json()['status'] == 'already_exists'
    with server.connect() as db:
        records = {r['id']: dict(r) for r in db.execute('SELECT * FROM sessions')}
        assert records['legacy']['survey_id'] is None
        assert records['survey-a']['segment_index'] == 0
        assert records['part2']['survey_id'] == 'survey-a'
        assert records['part2']['antenna_gain_dbi'] == 3
        assert db.execute('SELECT COUNT(*) FROM observations').fetchone()[0] == 3


def test_upload_validation_and_segment_collision(server):
    for bad in ({'survey_id': 'a'}, {'segment_index': 0},
                {'survey_id': 'a', 'segment_index': True},
                {'survey_id': 'a', 'segment_index': -1},
                {'survey_id': 'a', 'segment_index': 0, 'antenna_gain_dbi': '3'},
                {'survey_id': 'wrong', 'segment_index': 0},
                {'survey_id': 'a', 'segment_index': 1, 'antenna_gain_dbi': float('inf')}):
        assert _upload(server, 'a', **bad).status_code == 400
    assert _upload(server, 'a', survey_id='a', segment_index=0).status_code == 201
    assert _upload(server, 'b', survey_id='a', segment_index=1).status_code == 201
    assert _upload(server, 'c', survey_id='a', segment_index=1).status_code == 409
    with server.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0] == 2


def test_migration_preserves_existing_sessions_and_is_idempotent(server):
    with server.connect() as db:
        db.execute('INSERT INTO sessions(id,created_at,source,packets,track) VALUES(?,?,?,?,?)',
                   ('old', NOW.isoformat(), 'legacy', 0, 0))
    server.init()
    server.init()
    with server.connect() as db:
        cols = [r['name'] for r in db.execute('PRAGMA table_info(sessions)')]
        assert cols.count('survey_id') == 1
        assert cols.count('segment_index') == 1
        assert cols.count('antenna_gain_dbi') == 1
        assert db.execute('SELECT survey_id FROM sessions WHERE id=?', ('old',)).fetchone()[0] is None


def test_migration_from_original_five_column_database(tmp_path, monkeypatch):
    pytest.importorskip('flask')
    import app
    path = tmp_path / 'old.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript('''
            CREATE TABLE sessions(id TEXT PRIMARY KEY,created_at TEXT NOT NULL,
                source TEXT,packets INTEGER,track INTEGER);
            CREATE TABLE observations(id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,kind TEXT NOT NULL,ts TEXT,lat REAL,
                lon REAL,rssi REAL,snr REAL,accuracy REAL,payload_hex TEXT,
                node_id TEXT);
            INSERT INTO sessions VALUES('old','2026-12-05','WarDriver',1,0);
            INSERT INTO observations(session_id,kind) VALUES('old','packet');
        ''')
    monkeypatch.setattr(app, 'DB', path)
    app.init()
    app.init()
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT survey_id,segment_index,antenna_gain_dbi FROM sessions WHERE id="old"').fetchone() == (None, None, None)
        assert db.execute('SELECT COUNT(*) FROM observations').fetchone()[0] == 1


def test_unicode_receiver_survey_id_upload_and_backfill(server):
    # Valid Unicode receiver names are already permitted in WarDriver IDs.
    survey = 'Répéteur_測試_2026-12-05T10:00:00.000Z'
    assert _upload(server, survey, survey_id=survey, segment_index=0,
                   antenna_gain_dbi=3).status_code == 201
    assert _upload(server, 'segment-2').status_code == 201
    result = server.app.test_client().post('/api/sessions/metadata', json={
        'session_id': 'segment-2', 'survey_id': survey, 'segment_index': 1,
        'antenna_gain_dbi': 3}, headers={'Authorization': 'Bearer d1-test-token'})
    assert result.status_code == 200
    assert result.get_json()['status'] == 'metadata_updated'
    with server.connect() as db:
        row = db.execute('SELECT survey_id, segment_index FROM sessions WHERE id=?',
                         ('segment-2',)).fetchone()
        assert tuple(row) == (survey, 1)


def _backfill(server, sid, survey, index, *, gain=3, token='d1-test-token', **extra):
    return server.app.test_client().post('/api/sessions/metadata', json={
        'session_id': sid, 'survey_id': survey, 'segment_index': index,
        'antenna_gain_dbi': gain, **extra},
        headers={'Authorization': 'Bearer ' + token})


def test_metadata_backfill_is_authenticated_idempotent_and_packet_safe(server):
    assert _upload(server, 'drive-a').status_code == 201
    assert _upload(server, 'drive-a-rotated').status_code == 201
    assert _backfill(server, 'drive-a', 'drive-a', 0, token='wrong').status_code == 401
    assert _backfill(server, 'not-present', 'drive-a', 2).status_code == 404
    assert _backfill(server, 'drive-a', 'drive-a', 0).get_json()['status'] == 'metadata_updated'
    assert _backfill(server, 'drive-a', 'drive-a', 0).get_json()['status'] == 'already_exists'
    assert _backfill(server, 'drive-a-rotated', 'drive-a', 1).status_code == 200
    with server.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM observations').fetchone()[0] == 2
        assert db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0] == 2
        assert db.execute('SELECT COUNT(DISTINCT survey_id) FROM sessions').fetchone()[0] == 1
        assert db.execute('SELECT packets, track FROM sessions WHERE id=?',
                          ('drive-a-rotated',)).fetchone()[:] == (1, 0)


def test_backfill_rejects_conflicts_and_unexpected_payload(server):
    for sid in ('first', 'second', 'third'):
        assert _upload(server, sid).status_code == 201
    assert _backfill(server, 'first', 'first', 0).status_code == 200
    assert _backfill(server, 'second', 'first', 1).status_code == 200
    assert _backfill(server, 'third', 'first', 1).status_code == 409
    assert _backfill(server, 'second', 'second', 0).status_code == 409
    assert _backfill(server, 'first', 'first', 0, gain=6).status_code == 409
    assert _backfill(server, 'third', 'third', 0, packets=[]).status_code == 400
    assert _backfill(server, 'third', 'third', True).status_code == 400
    assert _backfill(server, 'third', 'bad\nname', 0).status_code == 400
    assert _backfill(server, 'third', 'bad\u202ename', 0).status_code == 400
    with server.connect() as db:
        assert db.execute('SELECT survey_id FROM sessions WHERE id=?', ('third',)).fetchone()[0] is None
        assert db.execute('SELECT COUNT(*) FROM observations').fetchone()[0] == 3


def test_backfilled_segments_count_once_for_c3_evidence(server):
    assert _upload(server, 'first').status_code == 201
    assert _upload(server, 'second').status_code == 201
    assert _backfill(server, 'first', 'first', 0).status_code == 200
    assert _backfill(server, 'second', 'first', 1).status_code == 200
    with server.connect() as db:
        rows, _ = load_bounded_observations(db, BOUNDS, 32)
    filtered, meta = filter_current_evidence(rows, BOUNDS, now=NOW.timestamp())
    assert filtered == []
    assert meta['insufficient_recent_cells'] == 1
