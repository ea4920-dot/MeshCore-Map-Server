"""C3-R1: selected-site backhaul accepts every height the planner may return."""
import sqlite3

import pytest

from stage_c3_backhaul_endpoint import ALLOWED_HEIGHTS, compute_site_backhaul
from stage_c3_planner_endpoint import HEIGHTS

PLAN = {
    'area': {'south': 51.50, 'west': -1.80, 'north': 51.65, 'east': -1.60},
    'candidate_height_m': 12, 'existing_height_m': 10,
    'max_radius_km': 15, 'radio_frequency_mhz': 869,
    'fresnel_clearance_fraction': 0.6,
}


def _connect_readonly(tmp_path):
    db_path = tmp_path / 'wardriver.sqlite'
    with sqlite3.connect(db_path) as db:
        db.execute('CREATE TABLE repeaters (public_key TEXT, name TEXT, lat REAL, lon REAL)')
        db.execute('CREATE TABLE observations (id INTEGER PRIMARY KEY, kind TEXT, ts TEXT, lat REAL, lon REAL, rssi REAL, snr REAL, payload_hex TEXT, node_id TEXT, session_id TEXT)')
    def connect():
        con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
        con.row_factory = sqlite3.Row
        return con
    return connect


def test_backhaul_heights_match_planner_contract():
    assert ALLOWED_HEIGHTS == HEIGHTS == (3, 5, 8, 10, 12)


@pytest.mark.parametrize('height', HEIGHTS)
def test_all_planner_heights_reach_connection_assessment(tmp_path, height):
    connect = _connect_readonly(tmp_path)
    checked_heights = []
    def assess(candidate, directory, validated, dem_dir):
        checked_heights.append(validated['candidate_height_m'])
        return {'connections': [], 'omitted_connection_count': 0}
    result = compute_site_backhaul({
        'planning': PLAN,
        'site': {'id': 'candidate-1', 'lat': 51.55, 'lon': -1.72, 'height_m': height},
    }, connect_readonly=connect, dem_directory=lambda: None, assess_connections=assess)
    assert checked_heights == [height]
    assert result['site']['height_m'] == height
    assert result['site']['backhaul_state'] == 'unknown_unverified'


@pytest.mark.parametrize('height', [0, 7, 11, 99, True])
def test_unassessed_heights_still_rejected(tmp_path, height):
    connect = _connect_readonly(tmp_path)
    with pytest.raises(ValueError, match='assessed installation heights'):
        compute_site_backhaul({
            'planning': PLAN,
            'site': {'id': 'candidate-1', 'lat': 51.55, 'lon': -1.72, 'height_m': height},
        }, connect_readonly=connect, dem_directory=lambda: None,
        assess_connections=lambda *a, **k: {'connections': [], 'omitted_connection_count': 0})
