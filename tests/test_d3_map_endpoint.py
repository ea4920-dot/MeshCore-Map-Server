"""D3-dev.4: bounded, opt-in confidence endpoint; no radio or RF ranking changes."""
from datetime import datetime, timezone
import sqlite3

import pytest

flask = pytest.importorskip('flask')
import app as server
from coverage_grid import generate_coverage_grid

BOUNDARY = {'south': 51.52, 'north': 51.58, 'west': -1.81, 'east': -1.73}


def payload(**changes):
    request = {
        'boundary': BOUNDARY, 'cell_size_m': 1000, 'max_cells': 200,
        'max_path_evaluations': 400, 'active_repeater_ids': None,
        'proposed_repeater': {'coordinates': [51.55, -1.77], 'antenna_height_m': 12},
        'receiver_antenna_height_m': 2, 'radio_frequency_mhz': 869.618,
        'fresnel_clearance_fraction': .6, 'required_link_margin_db': 0,
    }
    request.update(changes)
    return request


def fixture(tmp_path, monkeypatch, *, model_status='available'):
    db_path = tmp_path / 'wardriver.sqlite'
    monkeypatch.setattr(server, 'DB', db_path)
    server.init()
    grid = generate_coverage_grid(BOUNDARY, 1000, max_cells=200, include_geometry=True)
    target = next(c for c in grid['cells'] if not c['clipped'])
    def fake_model(settings):
        assert settings['active_repeater_ids'] is None
        return {
            'status': model_status,
            'cells': [{
                'cell_id': c['cell_id'], 'geometry': c['geometry'],
                'proposed_local_state': 'pass' if c['cell_id'] == target['cell_id'] else 'unassessed',
            } for c in grid['cells']],
            'computation_limits': {'status': 'not_reached' if model_status == 'available' else 'deadline'},
        }
    monkeypatch.setattr(server, 'run_coverage_assessment', fake_model)
    return db_path, target


def test_endpoint_joins_real_packet_and_survey_without_leaking_raw_data(tmp_path, monkeypatch):
    path, target = fixture(tmp_path, monkeypatch)
    p = target['sample_point']
    with sqlite3.connect(path) as db:
        for sid, survey in [('segment-1', 'survey-A'), ('segment-2', 'survey-B')]:
            db.execute('INSERT INTO sessions(id,created_at,survey_id) VALUES (?,?,?)',
                       (sid, '2026-12-05', survey))
            db.execute('''INSERT INTO observations(session_id,kind,ts,lat,lon,accuracy,payload_hex)
                          VALUES (?,?,?,?,?,?,?)''',
                       (sid, 'packet', datetime.now(timezone.utc).isoformat(),
                        p['lat'], p['lon'], 4, 'secret-payload'))
    response = server.app.test_client().post('/api/d3/coverage-confidence', json=payload())
    assert response.status_code == 200
    result = response.get_json()
    target_id = ','.join(map(str, target['cell_id']))
    selected = next(c for c in result['cells'] if c['cell_id'] == target_id)
    assert selected['classification'] == 'observed_and_modelled'
    assert selected['recent_distinct_d1_surveys'] == 2
    assert selected['observed_packet_count'] == 2
    assert selected['geometry']['type'] in ('Polygon', 'MultiPolygon')
    assert result['summary']['observation_scan']['sampled'] is False
    assert result['assessment']['scenario'] == 'hypothetical_proposed_site_not_verified'
    body = response.get_data(as_text=True)
    assert 'secret-payload' not in body and 'segment-1' not in body and 'survey-A' not in body


def test_partial_model_and_sample_explicit(tmp_path, monkeypatch):
    fixture(tmp_path, monkeypatch, model_status='partial')
    monkeypatch.setattr(server, 'load_bounded_observations', lambda *_: ([], {
        'sampled': True, 'rows_used': 10000, 'row_limit': 10000, 'strategy': 'sampled',
    }))
    response = server.app.test_client().post('/api/d3/coverage-confidence', json=payload())
    assert response.status_code == 200
    result = response.get_json()
    assert result['summary']['scan_completeness'] == 'partial'
    assert result['model_status'] == 'partial'
    assert result['summary']['observation_scan']['sampled'] is True
    assert all(c['observed_packet_count'] == 0 for c in result['cells'])


@pytest.mark.parametrize('change,code', [
    ({'max_cells': 201}, 413),
    ({'max_path_evaluations': 401}, 413),
    ({'active_repeater_ids': []}, 400),
    ({'cell_size_m': 2000}, 400),
    ({'boundary': {'south': 50, 'north': 52, 'west': -3, 'east': -1}}, 400),
])
def test_rejects_unsupported_or_oversized_requests(tmp_path, monkeypatch, change, code):
    fixture(tmp_path, monkeypatch)
    response = server.app.test_client().post('/api/d3/coverage-confidence', json=payload(**change))
    assert response.status_code == code


def test_endpoint_is_read_only(tmp_path, monkeypatch):
    path, _ = fixture(tmp_path, monkeypatch)
    def snapshot():
        with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as db:
            return tuple(db.iterdump())

    before = snapshot()

    response = server.app.test_client().post(
        '/api/d3/coverage-confidence',
        json=payload()
    )

    assert response.status_code == 200

    after = snapshot()

    assert after == before

    with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as db:
        assert db.execute(
            'SELECT COUNT(*) FROM observations'
        ).fetchone()[0] == 0


def ui_boundary(cell_size_m):
    """The same area the map UI requests for each square size (12 cells across, 10 km at 1 km)."""
    half_km = (10 if cell_size_m >= 1000 else cell_size_m * 12 / 1000) / 2
    lat, lon = 51.55, -1.77
    import math
    d_lat = half_km / 111.195
    d_lon = half_km / (111.195 * math.cos(math.radians(lat)))
    return {'south': lat - d_lat, 'north': lat + d_lat, 'west': lon - d_lon, 'east': lon + d_lon}


@pytest.mark.parametrize('cell_size_m', [1000, 500, 250])
def test_smaller_squares_stay_within_the_ui_budget(tmp_path, monkeypatch, cell_size_m):
    monkeypatch.setattr(server, 'DB', tmp_path / 'wardriver.sqlite')
    server.init()
    response = server.app.test_client().post('/api/d3/coverage-confidence', json=payload(
        boundary=ui_boundary(cell_size_m), cell_size_m=cell_size_m))
    assert response.status_code == 200, response.get_json()
    result = response.get_json()
    assert 0 < len(result['cells']) <= server.D3_UI_MAX_CELLS
    assert result['assessment']['cell_size_m'] == cell_size_m


def test_unsupported_square_size_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(server, 'DB', tmp_path / 'wardriver.sqlite')
    server.init()
    response = server.app.test_client().post('/api/d3/coverage-confidence',
                                             json=payload(cell_size_m=750))
    assert response.status_code == 400
