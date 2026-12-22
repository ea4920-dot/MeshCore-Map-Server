"""Short IDs are resolved by distance and history, without overclaiming."""
import sqlite3
from unittest.mock import patch

import pytest

import app as server
from coverage import normalize_directory
from location_lab import attribute_receptions
from repeater_matching import RepeaterMatcher, heard_day_counts, load_matcher
from stage_d2_repeater_evidence import assess_repeater_evidence

HERE = (51.56, -1.78)
NEAR = 'aa11' + '0' * 60      # about 3 km away
MIDDLE = 'aa22' + '0' * 60    # about 9 km away
FAR = 'aa33' + '0' * 60       # hundreds of km away


def repeater(key, lat, lon):
    return {'public_key': key, 'name': key[:4], 'lat': lat, 'lon': lon}


DIRECTORY = [repeater(NEAR, 51.587, -1.78), repeater(MIDDLE, 51.641, -1.78),
             repeater(FAR, 55.9, -3.2)]


def flood(prefix):
    """One-hop flood packet carrying a 1, 2 or 3-byte last-hop ID."""
    return f'11{((len(prefix) // 2 - 1) << 6) | 1:02x}{prefix}ffff'


def test_repeater_heard_on_other_days_wins_over_a_closer_stranger():
    result = RepeaterMatcher(DIRECTORY, {MIDDLE: 4}).classify(flood('aa'), *HERE)
    assert (result['evidence'], result['repeater_key']) == ('likely', MIDDLE)
    assert result['match_method'] == 'location'


def test_distance_alone_is_only_possible_and_never_named_as_a_match():
    result = RepeaterMatcher([DIRECTORY[0], DIRECTORY[2]]).classify(flood('aa'), *HERE)
    assert (result['evidence'], result['repeater_key']) == ('possible', None)
    assert result['candidate_key'] == NEAR


def test_two_plausible_repeaters_stay_ambiguous():
    result = RepeaterMatcher(DIRECTORY, {NEAR: 3, MIDDLE: 3}).classify(
        flood('aa'), 51.614, -1.78)
    assert (result['evidence'], result['repeater_key']) == ('ambiguous', None)


def test_all_candidates_too_far_away_stay_ambiguous():
    result = RepeaterMatcher(DIRECTORY, {FAR: 9}).classify(flood('aa'), 50.1, -5.5)
    assert result['evidence'] == 'ambiguous'


def test_heard_repeater_without_a_position_blocks_a_guess():
    directory = [DIRECTORY[1], DIRECTORY[2], repeater('aa44' + '0' * 60, None, None)]
    matcher = RepeaterMatcher(directory, {MIDDLE: 3, 'aa44' + '0' * 60: 3})
    assert matcher.classify(flood('aa'), *HERE)['repeater_key'] is None


def test_unique_long_id_is_unchanged():
    result = RepeaterMatcher(DIRECTORY).classify(flood('aa22'), *HERE)
    assert (result['evidence'], result['repeater_key'], result['match_method']) == (
        'likely', MIDDLE, 'id')


def test_history_counts_days_and_only_uses_unique_long_ids():
    rows = [('2026-12-01T09:00:00Z', flood('aa11')), ('2026-12-01T19:00:00Z', flood('aa11')),
            ('2026-12-02T09:00:00Z', flood('aa1100')), ('2026-12-03T09:00:00Z', flood('aa')),
            (None, flood('aa11'))]
    assert heard_day_counts(rows, DIRECTORY) == {NEAR: 2}


def test_zero_zero_is_not_a_position():
    entry = {'type': 2, 'public_key': NEAR, 'name': 'x', 'latitude': 0, 'longitude': 0.0}
    assert (normalize_directory([entry])[0]['lat'], normalize_directory([entry])[0]['lon']) == (None, None)
    on_equator = dict(entry, longitude=9.5)
    assert normalize_directory([on_equator])[0]['lat'] == 0


@pytest.fixture
def database(tmp_path):
    with patch.object(server, 'DB', tmp_path / 'wardriver.sqlite'):
        server.init()
        with server.connect() as db:
            db.executemany('INSERT INTO repeaters VALUES(:public_key,:name,:lat,:lon)',
                           DIRECTORY + [repeater('bb' * 32, 0, 0)])
            for day in (1, 2):
                db.execute('INSERT INTO sessions(id,created_at,survey_id,segment_index) VALUES(?,?,?,0)',
                           (f's{day}', 'now', f's{day}'))
                for payload in (flood('aa22'), flood('aa'), flood('aa')):
                    db.execute(
                        'INSERT INTO observations(session_id,kind,ts,lat,lon,rssi,accuracy,payload_hex)'
                        " VALUES(?,'packet',?,?,?,-100,5,?)",
                        (f's{day}', f'2026-12-0{day}T09:00:00+00:00', *HERE, payload))
        yield server


def test_coverage_reports_both_kinds_of_match(database):
    data = database.app.test_client().get('/api/coverage').get_json()
    assert data['identification'] == {
        'by_id': 2, 'by_location': 4, 'possible': 0, 'ambiguous': 0, 'unknown': 0}
    assert [r['public_key'] for r in data['heard_repeaters']] == [MIDDLE]
    assert data['heard_repeaters'][0]['likely_count'] == 6


def test_startup_clears_zero_positions_and_keeps_receptions(database):
    database.init()
    with database.connect() as db:
        assert tuple(db.execute("SELECT lat,lon FROM repeaters WHERE name='bbbb'").fetchone()) == (None, None)
        assert db.execute('SELECT COUNT(*) FROM observations').fetchone()[0] == 6


def test_matcher_cache_refreshes_when_receptions_arrive(database):
    with database.connect() as db:
        first = load_matcher(db, DIRECTORY)
        assert load_matcher(db, DIRECTORY) is first
        db.execute("INSERT INTO observations(session_id,kind,ts,payload_hex) VALUES('s1','packet','2026-12-09T09:00:00Z',?)",
                   (flood('aa22'),))
        assert load_matcher(db, DIRECTORY).heard_days[MIDDLE] == 3


def test_location_features_never_use_position_based_matches(database):
    """Otherwise the published position would be used as evidence for itself."""
    with database.connect() as db:
        rows = [dict(r) for r in db.execute('SELECT * FROM observations')]
        now = 1796200000.0
        report = assess_repeater_evidence(db, now=now)
    _, stats, diagnostics = attribute_receptions(rows, DIRECTORY)
    assert stats[MIDDLE]['observation_count'] == 2
    assert diagnostics['ambiguous_route_hash'] == 4
    assert report['scan']['ambiguous_route_rows'] == 4
