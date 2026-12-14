"""C3-R1: oversized selected-site backhaul retains honest evidence uncertainty."""
import sqlite3

from stage_c3_backhaul_endpoint import compute_site_backhaul
PLAN = {
    'area': {'south': 51.50, 'west': -1.80, 'north': 51.65, 'east': -1.60},
    'candidate_height_m': 5, 'existing_height_m': 10,
    'max_radius_km': 15, 'radio_frequency_mhz': 869,
    'fresnel_clearance_fraction': 0.6,
}
SITE = {'id': 'explore-70', 'lat': 51.55, 'lon': -1.72, 'height_m': 12}


def test_oversized_backhaul_is_bounded_and_partial(tmp_path):
    path = tmp_path / 'wardriver.sqlite'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE repeaters (public_key TEXT, name TEXT, lat REAL, lon REAL)')
        db.execute('CREATE TABLE observations (id INTEGER PRIMARY KEY, kind TEXT, ts TEXT, lat REAL, lon REAL, rssi REAL, snr REAL, payload_hex TEXT, node_id TEXT, session_id TEXT)')
        db.execute('INSERT INTO repeaters VALUES (?,?,?,?)', ('a'*64, 'Test repeater', 51.56, -1.71))
        db.executemany('INSERT INTO observations (kind, ts, lat, lon, rssi, snr, session_id) VALUES (?,?,?,?,?,?,?)',
                       [('packet', '2026-12-01T12:00:00Z', 51.55, -1.72, -110, 4, 's1') for _ in range(12000)])

    def ro():
        con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        con.row_factory = sqlite3.Row
        return con

    def fake_assess(candidate, directory, checked, dem_dir):
        return {'connections': [{'status':'terrain_clear', 'name':'Test repeater',
                                 'lat':51.56, 'lon':-1.71, 'distance_km':1.31,
                                 'fresnel_status':'sufficient_fresnel_clearance',
                                 'rf_diagnostics':{'status':'unavailable'}}],
                'omitted_connection_count':0}

    result = compute_site_backhaul({'planning':PLAN, 'site':SITE},
        connect_readonly=ro, dem_directory=lambda:None, assess_connections=fake_assess)
    assert result['status'] == 'modelled_not_verified'
    assert result['evidence']['partial_scan'] is True
    assert result['evidence']['sampling']['sampled'] is True
    assert result['evidence']['sampling']['rows_used'] == 10000
    assert result['evidence']['observations_scanned'] <= 10000
    path = result['site']['paths'][0]
    assert path['repeater_evidence_tier'] == 'unresolved_partial_scan'
    assert path['rf_link_verified'] is False
    assert path['candidate_backhaul_verified'] is False
    assert result['site']['backhaul_state'] == 'unknown_unverified'


def test_small_backhaul_keeps_complete_scan(tmp_path):
    path = tmp_path / 'wardriver.sqlite'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE repeaters (public_key TEXT, name TEXT, lat REAL, lon REAL)')
        db.execute('CREATE TABLE observations (id INTEGER PRIMARY KEY, kind TEXT, ts TEXT, lat REAL, lon REAL, rssi REAL, snr REAL, payload_hex TEXT, node_id TEXT, session_id TEXT)')
    def ro():
        con=sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        con.row_factory=sqlite3.Row
        return con
    result=compute_site_backhaul({'planning':PLAN, 'site':SITE},
        connect_readonly=ro, dem_directory=lambda:None,
        assess_connections=lambda *args, **kwargs: {'connections':[], 'omitted_connection_count':0})
    assert result['evidence']['partial_scan'] is False
    assert result['evidence']['sampling']['sampled'] is False
