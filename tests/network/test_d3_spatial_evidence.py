"""D3.2 synthetic spatial evidence: exact RF projection, conservative GPS and surveys."""
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from rf.coverage_grid import generate_coverage_grid, _project, _unproject
from network.spatial_evidence import assess_spatial_coverage, MAX_D3_OBSERVATIONS

BOUNDARY = {'west': -1.78, 'east': -1.76, 'south': 51.54, 'north': 51.56}
NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc).timestamp()


def setup():
    grid = generate_coverage_grid(BOUNDARY, 400)
    model = [{'cell_id': c['cell_id'], 'proposed_local_state': 'pass' if i % 2 else 'fail'}
             for i, c in enumerate(grid['cells'])]
    cell = next(c for c in grid['cells'] if not c['clipped'])
    return grid, model, cell


def packet(cell, **updates):
    row = {'kind': 'packet', 'lat': cell['sample_point']['lat'],
           'lon': cell['sample_point']['lon'], 'gps_accuracy_m': 4,
           'ts': '2026-12-05T10:00:00Z', 'survey_id': 'survey-A',
           'session_id': 'segment-1', 'rssi': -115,
           'payload_hex': 'private-radio-data'}
    row.update(updates)
    return row


def run(grid, model, rows, **kwargs):
    return assess_spatial_coverage(grid, model, rows, boundary=BOUNDARY,
                                   now=NOW, scan_completeness='complete', **kwargs)


def result_cell(report, cell):
    return next(row for row in report['cells'] if row['cell_id'] == ','.join(map(str, cell['cell_id'])))


def test_exact_grid_spatial_match_and_no_private_data():
    grid, model, cell = setup()
    before = deepcopy((grid, model))
    report = run(grid, model, [packet(cell)])
    match = result_cell(report, cell)
    assert match['observed_packet_count'] == 1
    assert match['recent_distinct_d1_surveys'] == 1
    assert report['summary']['spatial_join']['assigned_packets'] == 1
    assert (grid, model) == before
    assert 'private-radio-data' not in str(report)
    assert 'survey-A' not in str(report)
    assert 'segment-1' not in str(report)
    assert '51.54' not in str(report)


def test_rotated_segments_count_once_and_separate_recording_counts_twice():
    grid, model, cell = setup()
    rows = [packet(cell, session_id='part-1'), packet(cell, session_id='part-2'),
            packet(cell, survey_id='survey-B', session_id='part-3')]
    match = result_cell(run(grid, model, rows), cell)
    assert match['observed_packet_count'] == 3
    assert match['recent_distinct_d1_surveys'] == 2
    assert match['evidence_quality'] == 'repeated_recent_reception'
    assert match['survey_independence_verified'] is False


def test_same_survey_500_packets_does_not_qualify_as_repeated():
    grid, model, cell = setup()
    match = result_cell(run(grid, model, [packet(cell)] * 500), cell)
    assert match['recent_distinct_d1_surveys'] == 1
    assert match['evidence_quality'] == 'limited_recent_survey_evidence'


def test_legacy_session_ids_not_independent_surveys():
    grid, model, cell = setup()
    match = result_cell(run(grid, model, [packet(cell, survey_id=None, session_id=str(i))
                                           for i in range(10)]), cell)
    assert match['recent_distinct_d1_surveys'] == 0
    assert match['recent_legacy_packet_count'] == 10
    assert match['evidence_quality'] == 'recent_legacy_or_unidentified_survey'


def test_track_points_do_not_count_and_absent_packets_not_negative():
    grid, model, cell = setup()
    report = run(grid, model, [packet(cell, kind='track')])
    assert report['summary']['spatial_join']['non_packet_rows'] == 1
    assert all(not row['observed_reception'] for row in report['cells'])
    assert all(row['classification'] in ('modelled_only', 'insufficient_evidence')
               for row in report['cells'])


def test_missing_gps_accuracy_not_assigned():
    grid, model, cell = setup()
    report = run(grid, model, [packet(cell, gps_accuracy_m=None)])
    assert report['summary']['spatial_join']['missing_or_invalid_gps_accuracy'] == 1
    assert report['summary']['spatial_join']['assigned_packets'] == 0


def test_gps_uncertainty_crossing_cell_boundary_excluded():
    grid, model, cell = setup()
    center = (grid['projection_center']['lon'], grid['projection_center']['lat'])
    x, y = _project((cell['sample_point']['lon'], cell['sample_point']['lat']), center)
    size = grid['cell_size_m']
    x = cell['grid_column'] * size + 2
    lon, lat = _unproject((x, y), center)
    report = run(grid, model, [packet(cell, lon=lon, lat=lat, gps_accuracy_m=10)])
    assert report['summary']['spatial_join']['uncertain_cell_assignment'] == 1


def test_clipped_boundary_not_just_square_extent():
    grid, model, cell = setup()
    # Position close to the geographic boundary but inside a valid grid cell.
    lon, lat = -1.779999, 51.55
    report = run(grid, model, [packet(cell, lon=lon, lat=lat, gps_accuracy_m=20)])
    assert report['summary']['spatial_join']['assigned_packets'] == 0
    assert (report['summary']['spatial_join']['uncertain_cell_assignment']
            + report['summary']['spatial_join']['outside_grid']) == 1


def test_stale_and_recent_separated_without_dropping_historical_observation():
    grid, model, cell = setup()
    report = run(grid, model, [packet(cell, ts='2025-01-01T12:00:00Z')])
    match = result_cell(report, cell)
    assert match['historical_packet_count'] == 1
    assert match['recent_packet_count'] == 0
    assert match['observed_reception'] is True
    assert match['evidence_quality'] == 'historical_reception_only'


def test_future_and_invalid_timestamp_excluded():
    grid, model, cell = setup()
    report = run(grid, model, [packet(cell, ts='2027-01-01T00:00:00Z'),
                               packet(cell, ts='2026-12-05T10:00:00')])
    assert report['summary']['spatial_join']['future_packet_rows'] == 1
    assert report['summary']['spatial_join']['invalid_packet_rows'] == 1


def test_partial_scan_remains_explicitly_partial():
    grid, model, cell = setup()
    report = assess_spatial_coverage(grid, model, [packet(cell)], boundary=BOUNDARY,
                                     now=NOW, scan_completeness='partial')
    assert report['summary']['scan_completeness'] == 'partial'
    assert report['cells'][0]['observation_scope'] == 'supplied_sample_only'


def test_mismatched_grid_boundary_rejected_even_if_center_same():
    grid, model, _ = setup()
    wrong = {'west': -1.775, 'east': -1.765, 'south': 51.545, 'north': 51.555}
    with pytest.raises(ValueError, match='boundary'):
        assess_spatial_coverage(grid, model, [], boundary=wrong, now=NOW)


def test_mismatched_model_cell_ids_rejected():
    grid, model, _ = setup()
    model[0]['cell_id'] = (900, 900)
    with pytest.raises(ValueError, match='model cell'):
        run(grid, model, [])


def test_caps_fail_closed_not_partial():
    grid, model, cell = setup()
    with pytest.raises(ValueError, match='cap'):
        run(grid, model, (packet(cell) for _ in range(MAX_D3_OBSERVATIONS + 1)))


def test_empty_input_and_full_grid_output():
    grid, model, _ = setup()
    report = run(grid, model, [])
    assert report['summary']['total_cells'] == grid['cell_count']
    assert report['summary']['spatial_join']['assigned_packets'] == 0
    assert report['summary']['classification_counts']['observed_only'] == 0
