"""D3.1 classification contracts; synthetic inputs, no database or RF changes."""
from copy import deepcopy

import pytest

from stage_d3_coverage_confidence import classify_coverage_cells


def cell(cid, state):
    return {'cell_id': cid, 'proposed_local_state': state,
            'geometry': {'type': 'Polygon', 'coordinates': []}}


def packet(**updates):
    row = {'kind': 'packet', 'ts': '2026-12-05T12:00:00Z',
           'lat': 51.55, 'lon': -1.77, 'rssi': -115, 'payload_hex': 'aabb'}
    row.update(updates)
    return row


def test_four_distinct_classifications():
    result = classify_coverage_cells(
        [cell('a', 'pass'), cell('b', 'fail'), cell('c', 'pass'), cell('d', 'unassessed')],
        {'a': [packet()], 'b': [packet()]}, scan_completeness='complete')
    assert [c['classification'] for c in result['cells']] == [
        'observed_and_modelled', 'observed_only', 'modelled_only', 'insufficient_evidence']
    assert all(v == 1 for v in result['summary']['classification_counts'].values())


def test_one_packet_is_historical_reception_not_verified_coverage():
    result = classify_coverage_cells([cell(1, 'fail')], {1: [packet()]})
    assert result['cells'][0]['observed_reception'] is True
    assert result['cells'][0]['modelled_rf_pass'] is False
    assert 'continuous coverage' in result['limitations'][0]


def test_no_packets_does_not_prove_bad_coverage():
    for state in ('fail', 'unassessed'):
        result = classify_coverage_cells([cell(1, state)], {})
        assert result['cells'][0]['classification'] == 'insufficient_evidence'


def test_track_only_not_a_packet_reception():
    result = classify_coverage_cells([cell('x', 'pass')], {'x': [packet(kind='track')]})
    assert result['cells'][0]['classification'] == 'modelled_only'


def test_invalid_packet_time_and_coordinates_excluded():
    bad = [packet(ts='bad'), packet(lat=None), packet(lat=float('nan')),
           packet(lon=181), packet(lat=True), packet(ts='')]
    result = classify_coverage_cells([cell('x', 'unassessed')], {'x': bad})
    assert result['cells'][0]['observed_packet_count'] == 0


def test_multiple_packets_not_multiple_verified_surveys():
    result = classify_coverage_cells([cell(1, 'pass')], {1: [packet()] * 500})
    assert result['cells'][0]['observed_packet_count'] == 500
    assert 'survey independence' in result['limitations'][-1]


def test_partial_scan_not_promoted_to_negative_evidence():
    result = classify_coverage_cells([cell(1, 'pass')], {}, scan_completeness='partial')
    assert result['cells'][0]['classification'] == 'modelled_only'
    assert result['cells'][0]['observation_scope'] == 'supplied_sample_only'
    assert result['summary']['scan_completeness'] == 'partial'


def test_empty_grid_and_empty_observations():
    result = classify_coverage_cells([], {}, scan_completeness='complete')
    assert result['summary']['total_cells'] == 0
    assert result['cells'] == []


def test_does_not_mutate_inputs_or_leak_packet_data():
    cells = [cell('a', 'pass')]
    obs = {'a': [packet(payload_hex='sensitive-packet-data')]}
    before_cells, before_obs = deepcopy(cells), deepcopy(obs)
    result = classify_coverage_cells(cells, obs)
    assert cells == before_cells and obs == before_obs
    assert 'sensitive-packet-data' not in str(result)
    assert '51.55' not in str(result)


@pytest.mark.parametrize('model_cells,observations', [
    ([cell('a', 'pass'), cell('a', 'fail')], {}),
    ([cell('a', 'unknown')], {}),
    ([cell('a', 'pass')], {'b': [packet()]}),
    ([cell(-1, 'pass')], {}),
    ([cell('a', 'pass')], {'a': 'bad'}),
    ([cell('a', 'pass')], {'a': {'kind': 'packet'}}),
])
def test_invalid_inputs_fail_closed(model_cells, observations):
    with pytest.raises(ValueError):
        classify_coverage_cells(model_cells, observations)


def test_modelled_only_requires_explicit_pass():
    result = classify_coverage_cells([cell(0, 'unassessed'), cell(1, 'fail')], {})
    assert all(not row['modelled_rf_pass'] for row in result['cells'])


def test_no_side_effects_to_existing_planner_or_database():
    import inspect
    import stage_d3_coverage_confidence as d3
    source = inspect.getsource(d3)
    assert 'sqlite3' not in source
    assert 'requests' not in source
