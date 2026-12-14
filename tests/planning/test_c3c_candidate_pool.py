import pytest
from stage_c3_candidate_pool import propose_candidate_pool

PLAN = {'area': {'south': 51.5, 'north': 51.6, 'west': -1.9, 'east': -1.7},
        'grid_size': 9, 'max_radius_km': 12}

def test_bounded_diverse_pool_without_survey():
    result = propose_candidate_pool(PLAN, [], [], pool_size=12)
    assert len(result['candidate_pool']) == 12
    assert result['grid_points_evaluated'] == 81
    assert not result['has_usable_wardriving_targets']
    assert all(not site['radio_assessed'] for site in result['candidate_pool'])

def test_terrain_provenance_and_determinism():
    sampler = lambda lat, lon: 100 + (lat - 51.5) * 500
    a = propose_candidate_pool(PLAN, [{'lat': 51.58, 'lon': -1.8, 'weight': 2}],
                               [{'lat': 51.55, 'lon': -1.75}], terrain_elevation=sampler)
    b = propose_candidate_pool(PLAN, [{'lat': 51.58, 'lon': -1.8, 'weight': 2}],
                               [{'lat': 51.55, 'lon': -1.75}], terrain_elevation=sampler)
    assert a == b
    assert a['terrain_sampled_points'] == 81
    assert a['has_usable_wardriving_targets']
    assert all(s['ground_elevation_m'] is not None for s in a['candidate_pool'])

def test_missing_terrain_not_assumed_flat():
    result = propose_candidate_pool(PLAN, [], [], terrain_elevation=lambda lat, lon: None)
    assert result['terrain_sampled_points'] == 0
    assert all(s['ground_elevation_m'] is None for s in result['candidate_pool'])

def test_invalid_input_rejected():
    with pytest.raises(ValueError):
        propose_candidate_pool(PLAN, [], [], pool_size=21)
    with pytest.raises(ValueError):
        propose_candidate_pool(PLAN, [{'lat': 51.55, 'lon': -1.8, 'weight': -1}], [])
    with pytest.raises(ValueError):
        propose_candidate_pool(PLAN, [], [], terrain_elevation=lambda a,b: float('nan'))
