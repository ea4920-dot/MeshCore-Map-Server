"""D2-dev.4: authenticated confirmed-position backhaul, synthetic data only."""

from frontend_contract_source import combined_source
import sqlite3

from flask import Flask

from planning.backhaul_endpoint import compute_site_backhaul, register_c3_backhaul
from network.locations import ensure_schema, save_confirmation, validate_confirmation

KEY = 'a' * 64
PLAN = {
    'area': {'south': 51.5, 'north': 51.65, 'west': -1.8, 'east': -1.6},
    'candidate_height_m': 8, 'existing_height_m': 10,
    'max_radius_km': 15, 'radio_frequency_mhz': 869,
    'fresnel_clearance_fraction': 0.6,
}
SITE = {'id': 'site-1', 'lat': 51.55, 'lon': -1.72, 'height_m': 8}


def db_factory(tmp_path, *, confirmed=True, height_min=5, height_max=8):
    dbpath = tmp_path / 'wardriver.sqlite'
    with sqlite3.connect(dbpath) as db:
        db.execute('CREATE TABLE repeaters(public_key TEXT PRIMARY KEY, name TEXT, lat REAL, lon REAL)')
        db.execute('CREATE TABLE observations(id INTEGER PRIMARY KEY, kind TEXT, ts TEXT, lat REAL, lon REAL, rssi REAL, snr REAL, payload_hex TEXT, node_id TEXT, session_id TEXT)')
        db.execute('INSERT INTO repeaters VALUES (?,?,?,?)', (KEY, 'R', 51.56, -1.71))
        if confirmed:
            ensure_schema(db)
            save_confirmation(db, validate_confirmation({
                'public_key': KEY, 'lat': 51.58, 'lon': -1.73,
                'height_min_m': height_min, 'height_max_m': height_max,
            }))
    def ro():
        con = sqlite3.connect(dbpath.resolve().as_uri() + '?mode=ro', uri=True)
        con.row_factory = sqlite3.Row
        return con
    return ro


def fake_assessor(calls):
    def run(candidate, directory, checked, dem_dir):
        calls.append([(r['lat'], r['lon'], r.get('_existing_height_m', checked['existing_height_m'])) for r in directory])
        out = []
        for r in directory:
            h = r.get('_existing_height_m', checked['existing_height_m'])
            # Simulate terrain clearance at 5m but not 8m, deliberately
            # demonstrating that both height bounds must be assessed.
            out.append({
                'name': r['name'], 'lat': r['lat'], 'lon': r['lon'],
                'distance_km': 1.0, 'status': 'terrain_clear' if h == 5 else 'terrain_blocked',
                'fresnel_status': 'sufficient_fresnel_clearance' if h == 5 else 'insufficient_fresnel_clearance',
                'rf_diagnostics': {'status': 'unavailable'},
            })
        return {'connections': out, 'omitted_connection_count': 0}
    return run


def test_public_backhaul_does_not_expose_confirmed_location(tmp_path):
    connect = db_factory(tmp_path)
    calls = []
    result = compute_site_backhaul({'planning': PLAN, 'site': SITE},
        connect_readonly=connect, dem_directory=lambda: None,
        assess_connections=fake_assessor(calls))
    assert calls == [[(51.56, -1.71, 10.0)]]
    assert result['site']['paths'][0]['location_source'] == 'published_directory'
    assert result['site']['paths'][0]['lat'] == 51.56
    assert '51.58' not in str(result)
    assert result['confirmed_locations_applied'] is False


def test_authenticated_backhaul_uses_confirmed_coordinates_and_both_heights(tmp_path):
    connect = db_factory(tmp_path)
    calls = []
    result = compute_site_backhaul({'planning': PLAN, 'site': SITE},
        connect_readonly=connect, dem_directory=lambda: None,
        assess_connections=fake_assessor(calls), use_confirmed=True)
    assert calls == [[(51.58, -1.73, 5.0)], [(51.58, -1.73, 8.0)]]
    path = result['site']['paths'][0]
    assert path['public_key'] == KEY
    assert path['location_source'] == 'user_confirmed'
    assert path['height_range_m'] == [5.0, 8.0]
    assert path['height_range_assessment']['lower']['terrain_status'] == 'terrain_clear'
    assert path['height_range_assessment']['upper']['terrain_status'] == 'terrain_blocked'
    assert path['height_range_assessment']['both_terrain_clear'] is False
    assert path['rf_link_verified'] is False
    assert result['site']['backhaul_state'] == 'unknown_unverified'
    assert all(o['robust_height_range_path_count'] == 0 for o in result['antenna_options'])


def test_equal_height_only_one_assessment(tmp_path):
    connect = db_factory(tmp_path, height_min=5, height_max=5)
    calls = []
    result = compute_site_backhaul({'planning': PLAN, 'site': SITE},
        connect_readonly=connect, dem_directory=lambda: None,
        assess_connections=fake_assessor(calls), use_confirmed=True)
    assert len(calls) == 1
    assert result['site']['paths'][0]['height_range_assessment']['upper_assessed'] is True


def test_legacy_db_without_confirmation_table_still_works(tmp_path):
    connect = db_factory(tmp_path, confirmed=False)
    calls = []
    result = compute_site_backhaul({'planning': PLAN, 'site': SITE},
        connect_readonly=connect, dem_directory=lambda: None,
        assess_connections=fake_assessor(calls), use_confirmed=True)
    assert calls == [[(51.56, -1.71, 10.0)]]
    assert result['confirmed_locations_applied'] is False


def test_backhaul_authentication_is_opt_in_and_fails_closed():
    app = Flask(__name__)
    app.testing = True
    captured = []
    def runner(body, **kwargs):
        captured.append(kwargs)
        return {'status': 'modelled_not_verified'}
    register_c3_backhaul(app, connect_readonly=lambda: None,
                         dem_directory=lambda: None, runner=runner,
                         authorized=lambda: False)
    client = app.test_client()
    assert client.post('/api/lab/c3/backhaul', json={'planning': PLAN, 'site': SITE}).status_code == 200
    assert client.post('/api/lab/c3/backhaul', json={'planning': PLAN, 'site': SITE},
                       headers={'Authorization': 'Bearer wrong'}).status_code == 401
    assert len(captured) == 1


def test_ui_passes_token_only_when_entered():
    from pathlib import Path
    text = combined_source()
    assert "if(d2AuthToken)backhaulHeaders['Authorization']='Bearer '+d2AuthToken" in text
    assert 'localStorage.setItem' not in text[text.index('// D2-dev.3:'):]


def test_both_height_bounds_screened_only_with_valid_bidirectional_rf(tmp_path):
    connect = db_factory(tmp_path)
    def assessed(candidate, directory, checked, dem_dir):
        return {'connections': [{
            'name': r['name'], 'lat': r['lat'], 'lon': r['lon'],
            'distance_km': 1.0, 'status': 'terrain_clear',
            'fresnel_status': 'sufficient_fresnel_clearance',
            'rf_diagnostics': {
                'status': 'calculated',
                'radio_parameters': {'candidate': {'antenna_gain_dbi': 3.0,
                                                    'system_loss_db': 0.5}},
                'candidate_to_repeater': {'link_margin_db': 9.0},
                'repeater_to_candidate': {'link_margin_db': 8.0},
            },
        } for r in directory], 'omitted_connection_count': 0}
    result = compute_site_backhaul({'planning': PLAN, 'site': SITE},
        connect_readonly=connect, dem_directory=lambda: None,
        assess_connections=assessed, use_confirmed=True)
    assert result['antenna_options'][0]['robust_height_range_path_count'] == 1
    assert result['antenna_options'][1]['robust_height_range_path_count'] == 1
    assert result['antenna_options'][0]['paths'][0]['height_range_screening']['both_bounds_screened_plausible']
    assert result['site']['paths'][0]['rf_link_verified'] is False


def test_connection_engine_uses_individual_existing_height(monkeypatch):
    import planning.repeater_planner as rp
    class Dataset:
        def close(self):
            pass
    monkeypatch.setattr(rp, '_open_dem', lambda _: ([Dataset()], None, None))
    used = []
    def fake_los(*args, **kwargs):
        used.append(args[4])
        return {'geometric_los': True, 'terrain_failure_reason': None,
                'fresnel_status': 'sufficient_fresnel_clearance',
                'minimum_fresnel_clearance_m': 2.0,
                'minimum_fresnel_clearance_ratio': 0.9}
    monkeypatch.setattr(rp, '_los_analysis', fake_los)
    monkeypatch.setattr(rp, '_rf_path_diagnostics', lambda *a, **k: {'status': 'unavailable'})
    candidate = {'lat': 51.55, 'lon': -1.72}
    checked = rp.validate_connection_request({
        'candidate': candidate, **PLAN,
    })
    rp.assess_candidate_connections(candidate, [
        {'public_key': KEY, 'name': 'A', 'lat': 51.56, 'lon': -1.71, '_existing_height_m': 5.0},
        {'public_key': 'b'*64, 'name': 'B', 'lat': 51.57, 'lon': -1.71},
    ], checked, dem_dir=None)
    assert used == [5.0, 10.0]
