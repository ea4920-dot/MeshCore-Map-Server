"""D2-dev.4 final synthetic validation; never opens production data.

These are orchestration/regression tests, not real-world RF verification.
"""
from copy import deepcopy
import sqlite3

from planning.backhaul_endpoint import compute_site_backhaul
from planning.pipeline import run as run_c3_pipeline
from network.locations import (
    ensure_schema, save_confirmation, validate_confirmation, withdraw_confirmation,
)

KEY_A = 'a' * 64
KEY_B = 'b' * 64
PLAN = {
    'area': {'south': 51.5, 'north': 51.65, 'west': -1.8, 'east': -1.6},
    'candidate_height_m': 8, 'existing_height_m': 10,
    'max_radius_km': 15, 'radio_frequency_mhz': 869,
    'fresnel_clearance_fraction': 0.6,
}
SITE = {'id': 'candidate-1', 'lat': 51.55, 'lon': -1.72, 'height_m': 8}


def make_database(tmp_path):
    path = tmp_path / 'wardriver.sqlite'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE repeaters(public_key TEXT PRIMARY KEY, name TEXT, lat REAL, lon REAL)')
        db.execute('''CREATE TABLE observations(
            id INTEGER PRIMARY KEY, kind TEXT, ts TEXT, lat REAL, lon REAL,
            rssi REAL, snr REAL, payload_hex TEXT, node_id TEXT, session_id TEXT)''')
        db.executemany('INSERT INTO repeaters VALUES (?,?,?,?)', [
            (KEY_A, 'A', 51.56, -1.71),
            (KEY_B, 'B', 51.57, -1.70),
        ])
        ensure_schema(db)

    def readonly():
        db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
        db.row_factory = sqlite3.Row
        return db

    return path, readonly


def set_confirmation(path, *, lat=51.58, lon=-1.73, low=5, high=8):
    with sqlite3.connect(path) as db:
        save_confirmation(db, validate_confirmation({
            'public_key': KEY_A, 'lat': lat, 'lon': lon,
            'height_min_m': low, 'height_max_m': high,
        }))


def assessor(calls):
    """Synthetic deterministic terrain/RF outcomes keyed by the actual inputs."""
    def run(candidate, directory, checked, dem_dir):
        calls.append(tuple((r['public_key'], r['lat'], r['lon'],
                            r.get('_existing_height_m', checked['existing_height_m']))
                           for r in directory))
        connections = []
        for r in directory:
            h = r.get('_existing_height_m', checked['existing_height_m'])
            # Deliberately different lower/upper results: this tests wiring,
            # NOT the physical correctness of a terrain model.
            clear = h >= 8
            connections.append({
                'name': r['name'], 'lat': r['lat'], 'lon': r['lon'],
                'distance_km': 1.0,
                'status': 'terrain_clear' if clear else 'terrain_blocked',
                'fresnel_status': ('sufficient_fresnel_clearance' if clear
                                   else 'insufficient_fresnel_clearance'),
                'rf_diagnostics': {
                    'status': 'calculated',
                    'radio_parameters': {'candidate': {
                        'antenna_gain_dbi': 3.0, 'system_loss_db': 0.5,
                    }},
                    'candidate_to_repeater': {'link_margin_db': 6.0 if clear else -2.0},
                    'repeater_to_candidate': {'link_margin_db': 5.0 if clear else -3.0},
                },
            })
        return {'connections': connections, 'omitted_connection_count': 0}
    return run


def assess(readonly, calls, *, confirmed=True):
    return compute_site_backhaul(
        {'planning': deepcopy(PLAN), 'site': deepcopy(SITE)},
        connect_readonly=readonly, dem_directory=lambda: None,
        assess_connections=assessor(calls), use_confirmed=confirmed,
    )


def paths_by_key(result):
    return {path['public_key']: path for path in result['site']['paths']}


def test_confirmed_coordinates_height_bounds_and_withdrawal_restore_fallback(tmp_path):
    path, readonly = make_database(tmp_path)
    baseline_calls = []
    baseline = assess(readonly, baseline_calls)
    assert len(baseline_calls) == 1
    assert set(baseline_calls[0]) == {
        (KEY_A, 51.56, -1.71, 10.0), (KEY_B, 51.57, -1.70, 10.0),
    }
    assert baseline['confirmed_locations_applied'] is False
    assert paths_by_key(baseline)[KEY_A]['location_source'] == 'published_directory'

    set_confirmation(path)
    confirmed_calls = []
    confirmed = assess(readonly, confirmed_calls)
    assert len(confirmed_calls) == 2
    assert (KEY_A, 51.58, -1.73, 5.0) in confirmed_calls[0]
    assert confirmed_calls[1] == ((KEY_A, 51.58, -1.73, 8.0),)
    a = paths_by_key(confirmed)[KEY_A]
    b = paths_by_key(confirmed)[KEY_B]
    assert a['location_source'] == 'user_confirmed'
    assert a['existing_height_source'] == 'user_estimated_range'
    assert a['height_range_m'] == [5.0, 8.0]
    assert a['height_range_assessment']['lower']['terrain_status'] == 'terrain_blocked'
    assert a['height_range_assessment']['upper']['terrain_status'] == 'terrain_clear'
    assert a['height_range_assessment']['both_terrain_clear'] is False
    assert a['rf_link_verified'] is False
    assert b['location_source'] == 'published_directory'
    assert (b['lat'], b['lon']) == (51.57, -1.70)
    assert confirmed['site']['backhaul_state'] == 'unknown_unverified'

    with sqlite3.connect(path) as db:
        assert withdraw_confirmation(db, KEY_A) is True
        assert db.execute('SELECT lat,lon FROM repeaters WHERE public_key=?',
                          (KEY_A,)).fetchone() == (51.56, -1.71)
    restored_calls = []
    restored = assess(readonly, restored_calls)
    assert restored_calls == baseline_calls
    assert restored['confirmed_locations_applied'] is False
    assert paths_by_key(restored)[KEY_A]['location_source'] == 'published_directory'
    assert 'height_range_m' not in paths_by_key(restored)[KEY_A]


def test_correction_reassesses_new_coordinates_and_height_range(tmp_path):
    path, readonly = make_database(tmp_path)
    set_confirmation(path)
    set_confirmation(path, lat=51.59, lon=-1.74, low=10, high=12)
    calls = []
    result = assess(readonly, calls)
    assert (KEY_A, 51.59, -1.74, 10.0) in calls[0]
    assert calls[1] == ((KEY_A, 51.59, -1.74, 12.0),)
    assert paths_by_key(result)[KEY_A]['height_range_m'] == [10.0, 12.0]
    assert paths_by_key(result)[KEY_B]['location_source'] == 'published_directory'
    assert result['status'] == 'modelled_not_verified'


def test_public_backhaul_never_returns_private_confirmation(tmp_path):
    path, readonly = make_database(tmp_path)
    set_confirmation(path)
    calls = []
    public = assess(readonly, calls, confirmed=False)
    assert len(calls) == 1
    assert (KEY_A, 51.56, -1.71, 10.0) in calls[0]
    assert '51.58' not in str(public)
    assert '-1.73' not in str(public)
    assert public['confirmed_locations_applied'] is False


def test_c3_site_order_is_not_changed_by_separate_d2_backhaul(tmp_path):
    path, readonly = make_database(tmp_path)
    cells = {(0, i): [1_000_000, 'fail'] for i in range(4)}
    options = []
    for sid, covered in (('A', (0, 1, 2)), ('B', (3,))):
        entry = {'site_id': sid, 'lat': 51.55, 'lon': -1.72, 'height_m': 8,
                 'cells': deepcopy(cells)}
        for i in covered:
            entry['cells'][(0, i)][1] = 'pass'
        options.append(entry)

    def fixed_assessment(config, database, *, evaluation_sink, **kwargs):
        evaluation_sink(deepcopy(options), {})
        return {'candidate_pool': [], 'optimization': {'selected': []},
                'assessed_complete_options': len(options), 'incomplete': [],
                'skipped': [], 'terrain_work_units_consumed': 0,
                'elapsed_seconds': 0, 'evidence_diagnostics': {}}

    config = {'planning': {}}
    before = run_c3_pipeline(deepcopy(config), str(path),
                             assessment_runner=fixed_assessment)
    set_confirmation(path)
    assessed = assess(readonly, [], confirmed=True)
    assert assessed['confirmed_locations_applied'] is True
    after = run_c3_pipeline(deepcopy(config), str(path),
                            assessment_runner=fixed_assessment)
    before_ranking = [(r['rank'], r['site_id'], r['height_m'])
                      for r in before['recommendations']]
    after_ranking = [(r['rank'], r['site_id'], r['height_m'])
                     for r in after['recommendations']]
    assert before_ranking == after_ranking == [(1, 'A', 8), (2, 'B', 8)]
    assert before['practical_height'] == after['practical_height']
    assert before['recommendations'] == after['recommendations']
    assert before['recommendations'][0]['backhaul_state'] == 'not_assessed'


def test_confirmed_heights_reach_real_connection_engine(monkeypatch, tmp_path):
    """Inspect actual LOS-engine call arguments; model outcomes are stubbed."""
    import planning.repeater_planner as rp

    path, readonly = make_database(tmp_path)
    set_confirmation(path)
    used = []

    class FakeDataset:
        def close(self):
            pass

    def fake_los(datasets, first, second, first_height, second_height, **kwargs):
        used.append((second, second_height))
        return {
            'geometric_los': True,
            'terrain_failure_reason': None,
            'fresnel_status': 'sufficient_fresnel_clearance',
            'minimum_fresnel_clearance_m': 2.0,
            'minimum_fresnel_clearance_ratio': 0.9,
        }

    monkeypatch.setattr(rp, '_open_dem', lambda _: ([FakeDataset()], None, None))
    monkeypatch.setattr(rp, '_los_analysis', fake_los)
    monkeypatch.setattr(rp, '_rf_path_diagnostics',
                        lambda *args, **kwargs: {'status': 'unavailable'})
    result = compute_site_backhaul(
        {'planning': PLAN, 'site': SITE},
        connect_readonly=readonly, dem_directory=lambda: None,
        use_confirmed=True,
    )
    assert used.count(((51.58, -1.73), 5.0)) == 1
    assert used.count(((51.58, -1.73), 8.0)) == 1
    assert used.count(((51.57, -1.70), 10.0)) == 1
    assert result['confirmed_locations_applied'] is True
    assert paths_by_key(result)[KEY_A]['height_range_m'] == [5.0, 8.0]
    assert result['status'] == 'modelled_not_verified'
