"""D2 passive evidence eligibility; synthetic, offline, read-only tests."""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from stage_d2_repeater_evidence import assess_repeater_evidence

NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)
KEY_A = 'ab12' + '0' * 60
KEY_B = 'ab34' + '1' * 60
KEY_C = 'cd56' + '2' * 60


def packet(prefix='ab12', width=2, route_type=1):
    # route type 1: header, 1 hop with encoded hash width, payload
    assert len(prefix) == width * 2
    return bytes([route_type, (width - 1) * 64 + 1]).hex() + prefix + 'ff'


@pytest.fixture
def db():
    conn = sqlite3.connect(':memory:')
    conn.executescript('''
        CREATE TABLE repeaters(public_key TEXT PRIMARY KEY, name TEXT, lat REAL, lon REAL);
        CREATE TABLE sessions(id TEXT PRIMARY KEY, survey_id TEXT, segment_index INTEGER);
        CREATE TABLE observations(id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id TEXT, kind TEXT, ts TEXT, payload_hex TEXT);
    ''')
    for key, name in ((KEY_A, 'A'), (KEY_B, 'B'), (KEY_C, 'C')):
        conn.execute('INSERT INTO repeaters VALUES (?,?,NULL,NULL)', (key, name))
    yield conn
    conn.close()


def add(db, sid, survey, segment, *, payload=None, when=NOW, count=1, kind='packet'):
    db.execute('INSERT INTO sessions VALUES (?,?,?)', (sid, survey, segment))
    for _ in range(count):
        db.execute('INSERT INTO observations(session_id,kind,ts,payload_hex) VALUES (?,?,?,?)',
                   (sid, kind, when.isoformat(), payload or packet()))


def result(db, **kwargs):
    return assess_repeater_evidence(db, now=NOW.timestamp(), **kwargs)


def test_two_rotated_segments_are_only_one_survey(db):
    add(db, 'a0', 'survey-a', 0, count=20)
    add(db, 'a1', 'survey-a', 1, count=20)
    r = result(db)
    assert r['summary']['eligible_repeaters'] == 0
    assert r['repeaters'][0]['independent_d1_survey_count'] == 1
    assert r['repeaters'][0]['likely_packet_count'] == 40


def test_two_distinct_d1_surveys_make_likely_repeater_eligible(db):
    add(db, 'a0', 'survey-a', 0)
    add(db, 'b0', 'survey-b', 0)
    r = result(db)
    assert r['summary']['eligible_repeaters'] == 1
    assert r['repeaters'][0]['public_key'] == KEY_A
    assert r['repeaters'][0]['evidence_class'] == 'likely_last_hop_not_direct'
    assert r['repeaters'][0]['observed_hash_widths_bytes'] == [2]
    assert r['repeaters'][0]['eligible_for_location_confirmation'] is True


def test_legacy_sessions_do_not_establish_independence(db):
    add(db, 'legacy-1', None, None)
    add(db, 'legacy-2', None, None)
    r = result(db)
    assert r['summary']['eligible_repeaters'] == 0
    assert r['scan']['legacy_or_missing_survey_rows'] == 2
    assert r['repeaters'] == []


def test_ambiguous_one_byte_hash_is_excluded(db):
    add(db, 'a0', 'survey-a', 0, payload=packet('ab', width=1))
    add(db, 'b0', 'survey-b', 0, payload=packet('ab', width=1))
    r = result(db)
    assert r['summary']['eligible_repeaters'] == 0
    assert r['scan']['ambiguous_route_rows'] == 2


def test_non_flood_and_malformed_packets_are_not_attributed(db):
    add(db, 'a0', 'survey-a', 0, payload=packet(route_type=2))
    add(db, 'b0', 'survey-b', 0, payload='invalid')
    r = result(db)
    assert r['repeaters'] == []
    assert r['scan']['unknown_or_unsupported_route_rows'] == 2


def test_stale_and_future_packets_do_not_qualify(db):
    add(db, 'a0', 'survey-a', 0, when=NOW - timedelta(days=181))
    add(db, 'b0', 'survey-b', 0, when=NOW + timedelta(days=3))
    r = result(db)
    assert r['scan']['stale_or_future_rows'] == 2
    assert r['repeaters'] == []


def test_missing_time_and_track_do_not_qualify(db):
    add(db, 'a0', 'survey-a', 0, when=NOW, kind='track')
    add(db, 'b0', 'survey-b', 0, when=NOW)
    db.execute('UPDATE observations SET ts=NULL WHERE session_id=?', ('b0',))
    r = result(db)
    assert r['scan']['scanned_packet_rows'] == 1
    assert r['scan']['missing_or_invalid_time_rows'] == 1


def test_partial_scan_never_claims_absence_as_failure(db):
    add(db, 'a0', 'survey-a', 0, count=3)
    r = result(db, max_packet_rows=2)
    assert r['status'] == 'partial'
    assert r['scan']['complete'] is False
    assert r['repeaters'][0]['eligibility_state'] == 'undetermined_partial_scan'
    assert r['summary']['eligible_repeaters'] == 0


def test_partial_scan_positive_evidence_is_lower_bound(db):
    add(db, 'a0', 'survey-a', 0)
    add(db, 'b0', 'survey-b', 0)
    add(db, 'c0', 'survey-c', 0)
    r = result(db, max_packet_rows=2)
    assert r['status'] == 'partial'
    assert r['summary']['eligible_repeaters'] == 1


def test_readonly_connection_and_no_database_changes(tmp_path):
    path = tmp_path / 'wardriver.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript('''
          CREATE TABLE repeaters(public_key TEXT PRIMARY KEY, name TEXT);
          CREATE TABLE sessions(id TEXT PRIMARY KEY, survey_id TEXT, segment_index INTEGER);
          CREATE TABLE observations(id INTEGER PRIMARY KEY, session_id TEXT, kind TEXT, ts TEXT, payload_hex TEXT);
        ''')
        db.execute('INSERT INTO repeaters VALUES (?,?)', (KEY_A, 'A'))
    ro = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    try:
        assert result(ro)['summary']['directory_repeaters'] == 1
    finally:
        ro.close()


@pytest.mark.parametrize('kwargs', [
    {'now': float('nan')}, {'days': 0}, {'days': True},
    {'max_packet_rows': 0}, {'max_packet_rows': 1.5},
])
def test_invalid_scan_configuration_rejected(db, kwargs):
    with pytest.raises(ValueError):
        assess_repeater_evidence(db, **kwargs)


def test_more_than_ten_thousand_packets_not_rejected(db):
    add(db, 'a0', 'survey-a', 0, count=10001)
    add(db, 'b0', 'survey-b', 0)
    r = result(db)
    assert r['status'] == 'complete'
    assert r['scan']['scanned_packet_rows'] == 10002
    assert r['summary']['eligible_repeaters'] == 1
