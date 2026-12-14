"""D3.5 synthetic comparison: evidence versus hypothetical modelled coverage."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import pytest
from rf.coverage_grid import generate_coverage_grid, _project, _unproject
from network.spatial_evidence import assess_spatial_coverage

BOUNDARY = {'south': 51.52, 'north': 51.58, 'west': -1.81, 'east': -1.73}
NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)

def scenario():
    grid = generate_coverage_grid(BOUNDARY, 1000, max_cells=200, include_geometry=True)
    cells = [c for c in grid['cells'] if not c['clipped']][:4]
    assert len(cells) == 4
    states = {cells[0]['cell_id']: 'pass', cells[1]['cell_id']: 'fail',
              cells[2]['cell_id']: 'pass', cells[3]['cell_id']: 'unassessed'}
    model = [{'cell_id': c['cell_id'],
              'proposed_local_state': states.get(c['cell_id'], 'unassessed')}
             for c in grid['cells']]
    return grid, model, cells

def packet(cell, **changes):
    row = {'kind': 'packet', 'lat': cell['sample_point']['lat'],
           'lon': cell['sample_point']['lon'], 'gps_accuracy_m': 4,
           'ts': NOW.isoformat(), 'survey_id': 'survey-A',
           'session_id': 'segment-0', 'payload_hex': 'PRIVATE_PAYLOAD'}
    row.update(changes)
    return row

def evidence_rows(cells):
    return [packet(cells[0], session_id='segment-0'),
            packet(cells[0], session_id='segment-1'),
            packet(cells[0], survey_id='survey-B', session_id='segment-2'),
            packet(cells[1], survey_id='survey-C', session_id='segment-3')]

def assess(grid, model, rows, scope='complete'):
    return assess_spatial_coverage(grid, model, rows, boundary=BOUNDARY,
                                   now=NOW.timestamp(), scan_completeness=scope)

def selected(result, cell):
    cid = ','.join(map(str, cell['cell_id']))
    return next(r for r in result['cells'] if r['cell_id'] == cid)

def test_four_way_comparison_and_no_negative_inference():
    grid, model, cells = scenario()
    rows = evidence_rows(cells)
    before = deepcopy((grid, model, rows))
    result = assess(grid, model, rows)
    assert [selected(result, c)['classification'] for c in cells] == [
        'observed_and_modelled', 'observed_only',
        'modelled_only', 'insufficient_evidence']
    assert selected(result, cells[1])['model_state'] == 'fail'
    assert selected(result, cells[1])['observed_reception'] is True
    assert selected(result, cells[2])['observed_reception'] is False
    assert result['summary']['spatial_join']['assigned_packets'] == 4
    assert (grid, model, rows) == before

def test_rotated_segments_count_once():
    grid, model, cells = scenario()
    first = selected(assess(grid, model, evidence_rows(cells)), cells[0])
    assert first['observed_packet_count'] == 3
    assert first['recent_distinct_d1_surveys'] == 2
    assert first['evidence_quality'] == 'repeated_recent_reception'
    assert first['survey_independence_verified'] is False

def test_many_packets_from_one_survey_not_repeated_evidence():
    grid, model, cells = scenario()
    rows = [packet(cells[0], session_id=f'segment-{i//500}') for i in range(1200)]
    first = selected(assess(grid, model, rows), cells[0])
    assert first['recent_distinct_d1_surveys'] == 1
    assert first['evidence_quality'] == 'limited_recent_survey_evidence'

def test_tracks_and_missing_accuracy_do_not_establish_cell_reception():
    grid, model, cells = scenario()
    rows = [packet(cells[0], kind='track'),
            packet(cells[0], gps_accuracy_m=None),
            packet(cells[0], gps_accuracy_m=0)]
    result = assess(grid, model, rows)
    assert selected(result, cells[0])['classification'] == 'modelled_only'
    counts = result['summary']['spatial_join']
    assert counts['non_packet_rows'] == 1
    assert counts['missing_or_invalid_gps_accuracy'] == 2
    assert counts['assigned_packets'] == 0

def test_boundary_uncertainty_not_misassigned():
    grid, model, cells = scenario()
    cell = cells[1]
    center = (grid['projection_center']['lon'], grid['projection_center']['lat'])
    _, y = _project((cell['sample_point']['lon'], cell['sample_point']['lat']), center)
    x = cell['grid_column'] * grid['cell_size_m'] + 2
    lon, lat = _unproject((x, y), center)
    result = assess(grid, model, [packet(cell, lat=lat, lon=lon, gps_accuracy_m=15)])
    assert result['summary']['spatial_join']['uncertain_cell_assignment'] == 1
    assert selected(result, cell)['classification'] == 'insufficient_evidence'

def test_historical_reception_still_observed_but_not_recent():
    grid, model, cells = scenario()
    old = (NOW - timedelta(days=220)).isoformat()
    result = assess(grid, model, [packet(cells[1], ts=old)])
    cell = selected(result, cells[1])
    assert cell['classification'] == 'observed_only'
    assert cell['evidence_quality'] == 'historical_reception_only'
    assert cell['recent_distinct_d1_surveys'] == 0

def test_legacy_sessions_do_not_become_independent_surveys():
    grid, model, cells = scenario()
    rows = [packet(cells[0], survey_id=None, session_id=f'old-{i}') for i in range(4)]
    cell = selected(assess(grid, model, rows), cells[0])
    assert cell['recent_distinct_d1_surveys'] == 0
    assert cell['recent_legacy_packet_count'] == 4

def test_partial_scan_does_not_prove_absence():
    grid, model, cells = scenario()
    result = assess(grid, model, evidence_rows(cells)[:1], 'partial')
    assert result['summary']['scan_completeness'] == 'partial'
    assert selected(result, cells[2])['observation_scope'] == 'supplied_sample_only'
    assert selected(result, cells[2])['classification'] == 'modelled_only'

def test_no_private_packet_or_survey_data_leaked():
    grid, model, cells = scenario()
    body = json.dumps(assess(grid, model, evidence_rows(cells)))
    for private in ('PRIVATE_PAYLOAD', 'survey-A', 'segment-0', '"rssi"', '"snr"'):
        assert private not in body

def test_model_change_does_not_rewrite_reception_evidence():
    grid, model, cells = scenario()
    before = assess(grid, model, evidence_rows(cells))
    modified = deepcopy(model)
    for item in modified:
        if item['cell_id'] == cells[0]['cell_id']:
            item['proposed_local_state'] = 'fail'
    after = assess(grid, modified, evidence_rows(cells))
    b, a = selected(before, cells[0]), selected(after, cells[0])
    assert (b['classification'], a['classification']) == ('observed_and_modelled', 'observed_only')
    assert b['observed_packet_count'] == a['observed_packet_count'] == 3
    assert b['recent_distinct_d1_surveys'] == a['recent_distinct_d1_surveys'] == 2

def test_endpoint_synthetic_comparison_and_partial_scan(tmp_path, monkeypatch):
    pytest.importorskip('flask')
    import app as server
    db_path = tmp_path / 'wardriver.sqlite'
    monkeypatch.setattr(server, 'DB', db_path)
    server.init()
    grid, model, cells = scenario()
    def fake_model(settings):
        return {'status': 'available',
                'cells': [{**c, 'geometry': grid['cells'][i]['geometry']}
                          for i, c in enumerate(model)],
                'computation_limits': {'status': 'not_reached'}}
    monkeypatch.setattr(server, 'run_coverage_assessment', fake_model)
    with sqlite3.connect(db_path) as db:
        for i, survey in enumerate(('survey-A', 'survey-A', 'survey-B', 'survey-C')):
            db.execute('INSERT INTO sessions(id,created_at,survey_id) VALUES (?,?,?)',
                       (f'segment-{i}', NOW.isoformat(), survey))
        for i, row in enumerate(evidence_rows(cells)):
            db.execute('INSERT INTO observations(session_id,kind,ts,lat,lon,accuracy,payload_hex) VALUES (?,?,?,?,?,?,?)',
                       (f'segment-{i}', 'packet', datetime.now(timezone.utc).isoformat(),
                        row['lat'], row['lon'], row['gps_accuracy_m'], 'PRIVATE_PAYLOAD'))
    request = {
        'boundary': BOUNDARY, 'cell_size_m': 1000, 'max_cells': 200,
        'max_path_evaluations': 400, 'active_repeater_ids': None,
        'proposed_repeater': {'coordinates': [51.55, -1.77], 'antenna_height_m': 12},
        'receiver_antenna_height_m': 2, 'radio_frequency_mhz': 869.618,
        'fresnel_clearance_fraction': .6, 'required_link_margin_db': 0,
    }
    response = server.app.test_client().post('/api/d3/coverage-confidence', json=request)
    assert response.status_code == 200
    data = response.get_json()
    assert data['assessment']['scenario'] == 'hypothetical_proposed_site_not_verified'
    assert [selected(data, c)['classification'] for c in cells] == [
        'observed_and_modelled', 'observed_only',
        'modelled_only', 'insufficient_evidence']
    assert selected(data, cells[0])['recent_distinct_d1_surveys'] == 2
    assert data['summary']['observation_scan']['sampled'] is False
    assert 'PRIVATE_PAYLOAD' not in response.get_data(as_text=True)
    monkeypatch.setattr(server, 'load_bounded_observations',
                        lambda *_: ([], {'sampled': True, 'rows_used': 10000,
                                         'row_limit': 10000, 'strategy': 'synthetic_partial'}))
    response = server.app.test_client().post('/api/d3/coverage-confidence', json=request)
    assert response.status_code == 200
    data = response.get_json()
    assert data['summary']['scan_completeness'] == 'partial'
    assert data['summary']['observation_scan']['sampled'] is True
    assert selected(data, cells[0])['classification'] == 'modelled_only'
