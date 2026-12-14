"""C3-R1: >10k real HTTP-to-pipeline sampling regression (synthetic RF only).

No production database, terrain files, Docker or network requests are used.
RF outcomes are deliberately simulated to isolate the planner integration.
"""
import sqlite3
from datetime import datetime, timezone

import pytest
from flask import Flask

import stage_c3_assessment_service as service
import stage_c3_planner_endpoint as endpoint


BOUNDS = {'south': 51.50, 'north': 51.60, 'west': -1.85, 'east': -1.70}
SITES = [{'id': f'S{i}', 'lat': 51.53 + i * 0.005, 'lon': -1.80 + i * 0.01}
         for i in range(6)]


def _database(path, concentrated):
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE repeaters (public_key TEXT, name TEXT, lat REAL, lon REAL)')
        db.execute('CREATE TABLE observations ('
                   'id INTEGER PRIMARY KEY, kind TEXT, ts TEXT, lat REAL, lon REAL, '
                   'rssi REAL, snr REAL, payload_hex TEXT, node_id TEXT, session_id TEXT)')
        rows = []
        for i in range(12000):
            if concentrated:
                lat = 51.511 + (i % 10) * 0.0001
                lon = -1.841 + (i % 10) * 0.0001
            else:
                tile = i % 16
                y, x = divmod(tile, 4)
                lat = 51.50 + (y + 0.25 + (i % 5) / 10) * 0.025
                lon = -1.85 + (x + 0.25 + (i % 7) / 14) * 0.0375
            rows.append(('packet', '2026-12-04T10:00:00+00:00',
                         lat, lon, -112.0, -5.0, f'session-{(i // 16) % 4}'))
        db.executemany(
            'INSERT INTO observations(kind,ts,lat,lon,rssi,snr,session_id) '
            'VALUES (?,?,?,?,?,?,?)', rows)


def _fake_coverage(request, **kwargs):
    lat = request['proposed_repeater']['coordinates'][0]
    site_index = min(range(6), key=lambda i: abs(lat - SITES[i]['lat']))
    return {'status': 'available', 'computation_limits': {'status': 'not_reached'},
            'cells': [{'cell_id': (i, 0), 'area_m2': 1_000_000,
                       'existing_state': 'unknown',
                       'proposed_local_state': 'pass' if i == site_index else 'fail'}
                      for i in range(6)]}


@pytest.mark.parametrize('network_mode', ['0', '1'])
@pytest.mark.parametrize('concentrated', [False, True],
                         ids=['balanced-survey', 'concentrated-survey'])
def test_oversized_survey_returns_five_sites_through_http(tmp_path, monkeypatch, concentrated, network_mode):
    monkeypatch.setenv('RF_C3_NETWORK_AWARE', network_mode)
    path = tmp_path / 'wardrive.sqlite'
    _database(path, concentrated)
    monkeypatch.setattr(service, 'validate_plan_request',
                        lambda config, **kwargs: {'area': BOUNDS, 'area_km2': 75.0,
                                                   'max_radius_km': 35})
    monkeypatch.setattr(service, 'propose_candidate_pool',
                        lambda *args, **kwargs: {'candidate_pool': SITES})
    # Endpoint input validation is separately covered by test_c3p_planner_endpoint.py.
    monkeypatch.setattr(endpoint, '_validate', lambda document, validate: document)
    app = Flask(__name__)
    app.testing = True
    endpoint.register_c3_planner(
        app, database_path=str(path),
        validate_assessment=lambda _: {'boundary': BOUNDS,
                                       'proposed_repeater': {'antenna_height_m': 12}},
        open_terrain=lambda _: ([], 'available', None),
        terrain_directory=lambda: tmp_path,
        assess_coverage=_fake_coverage)
    response = app.test_client().post(
        '/api/lab/plan/c3',
        json={'planning': {'candidate_height_m': 12, 'area': BOUNDS}, 'assessment': {}})
    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    assert body['planner_engine'] == 'C3'
    assert len(body['recommendations']) == 5
    assert body['assessment_summary']['assessed_complete_options'] == 30
    assert body['observation_sampling']['sampled'] is True
    assert body['observation_sampling']['rows_used'] == 10000
    assert body['observation_sampling']['coverage_completeness'] == 'partial'
    assert body['current_evidence']['current_supported_cells'] > 0
    assert body['backhaul_assessment'] == (
        'insufficient_evidence' if network_mode == '1' else 'not_assessed_in_web_request')
    if network_mode == '1':
        assert all(site['backhaul_state'] == 'unknown_unverified' for site in body['recommendations'])
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT COUNT(*) FROM observations').fetchone()[0] == 12000


def test_concentrated_area_fills_unused_spatial_quota(tmp_path):
    from stage_c3_current_evidence import load_bounded_observations
    path = tmp_path / 'wardrive.sqlite'
    _database(path, concentrated=True)
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        rows, metadata = load_bounded_observations(db, BOUNDS, 10000)
    assert len(rows) == 10000
    assert metadata['spatial_historical_rows'] == 625
    assert metadata['global_recent_fill_rows'] == 9375
    assert metadata['sampled'] is True
