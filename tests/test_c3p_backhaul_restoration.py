"""C3 selected-site backhaul: preserve evidence, coordinates and uncertainty."""

from frontend_contract_source import combined_source
import sqlite3
from pathlib import Path

import pytest
from jinja2 import Environment

from stage_c3_backhaul_endpoint import compute_site_backhaul, register_c3_backhaul
from flask import Flask


PLAN = {
    'area': {'south': 51.50, 'west': -1.80, 'north': 51.65, 'east': -1.60},
    'candidate_height_m': 5, 'existing_height_m': 10,
    'max_radius_km': 15, 'radio_frequency_mhz': 869,
    'fresnel_clearance_fraction': 0.6,
}
SITE = {'id': 'explore-70', 'lat': 51.55, 'lon': -1.72, 'height_m': 12}


def _db(tmp_path):
    db = tmp_path / 'wardriver.sqlite'
    with sqlite3.connect(db) as con:
        con.execute('CREATE TABLE repeaters (public_key TEXT, name TEXT, lat REAL, lon REAL)')
        con.execute('CREATE TABLE observations (id INTEGER PRIMARY KEY, kind TEXT, ts TEXT, lat REAL, lon REAL, rssi REAL, snr REAL, payload_hex TEXT, node_id TEXT, session_id TEXT)')
        con.execute('INSERT INTO repeaters VALUES (?,?,?,?)', ('a'*64, 'Test repeater', 51.56, -1.71))
    def connect_ro():
        con=sqlite3.connect(f'file:{db}?mode=ro', uri=True)
        con.row_factory=sqlite3.Row
        return con
    return connect_ro


def test_site_specific_height_and_coordinates_preserved(tmp_path):
    connect_ro=_db(tmp_path)
    checks=[]
    def fake_assess(candidate, directory, validated, dem_dir):
        checks.append((candidate, validated['candidate_height_m']))
        return {'connections': [{
            'status': 'terrain_clear', 'name': 'Test repeater',
            'lat': 51.56, 'lon': -1.71, 'distance_km': 1.31,
            'fresnel_status': 'sufficient_fresnel_clearance',
            'rf_diagnostics': {'status': 'unavailable'}
        }], 'omitted_connection_count': 0}
    result=compute_site_backhaul({'planning': PLAN, 'site': SITE},
        connect_readonly=connect_ro, dem_directory=lambda: None,
        assess_connections=fake_assess)
    assert checks == [({'lat': SITE['lat'], 'lon': SITE['lon']}, 12)]
    path=result['site']['paths'][0]
    assert path['lat'] == 51.56 and path['lon'] == -1.71
    assert path['repeater_evidence_tier'] == 'directory_only_no_match_in_scan'
    assert path['rf_link_verified'] is False
    assert result['site']['backhaul_state'] == 'unknown_unverified'
    assert [x['screened_path_count'] for x in result['antenna_options']] == [0, 0]


def test_rejects_unassessed_height_and_outside_area(tmp_path):
    connect_ro = _db(tmp_path)
    for site in ({**SITE, 'height_m': 99}, {**SITE, 'lat': 52.0}):
        with pytest.raises(ValueError):
            compute_site_backhaul({'planning': PLAN, 'site': site},
                connect_readonly=connect_ro, dem_directory=lambda: None)


def test_route_rejects_bad_json_and_preserves_readonly_runner():
    app=Flask(__name__)
    app.testing=True
    calls=[]
    def runner(body, **kwargs):
        calls.append(body)
        return {'status': 'modelled_not_verified'}
    register_c3_backhaul(app, connect_readonly=lambda: None,
                         dem_directory=lambda: None, runner=runner)
    client=app.test_client()
    assert client.post('/api/lab/c3/backhaul', data='x').status_code == 415
    assert client.post('/api/lab/c3/backhaul', json={'planning':PLAN, 'site':SITE}).status_code == 200
    assert len(calls) == 1


def test_single_planner_with_numbered_paths_and_jinja_render():
    template=Path(__file__).resolve().parents[1] / 'templates' / 'index.html'
    src=combined_source()
    Environment().parse(src)
    assert 'c3-ranked-pin' in src
    assert "fetch('/api/lab/c3/backhaul'" in src
    assert "fetch('/api/lab/coverage-assessment/repeaters'" in src
    assert 'connectionPathsLayer' in src
    assert "fetch('/api/lab/plan/c3'" in src
    assert "fetch('/api/lab/stage-b/explore'" not in src
