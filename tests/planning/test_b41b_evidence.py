from planning.area_evidence_weights import assign_evidence_weights
from planning.area_coverage_adapter import rank_assessed_candidates


def cell(cid, west, east, proposed='pass', existing='fail'):
    return {'cell_id': cid, 'area_m2': 100, 'existing_state': existing,
            'proposed_local_state': proposed,
            'geometry': {'type': 'MultiPolygon', 'coordinates': [[[
                [west, 0], [east, 0], [east, 1], [west, 1], [west, 0]
            ]]]}}


def target(lon, category='weak', weight=1):
    return {'lat': .5, 'lon': lon, 'weight': weight, 'category': category}


def assessment(cells):
    return {'status': 'available', 'computation_limits': {'status': 'not_reached'},
            'candidate_backhaul': {'state': 'unknown'}, 'cells': cells}


def test_spatial_matching_and_uncertain_priority():
    weights, d = assign_evidence_weights([cell('a', 0, 1), cell('b', 1, 2)],
                                         [target(.5), target(1.5, 'uncertain_survey', .35)])
    assert weights == {'a': 2, 'b': 1.35}
    assert d['matched_target_count'] == 2


def test_boundary_single_owner_and_cap():
    weights, d = assign_evidence_weights([cell('b', 1, 2), cell('a', 0, 1)],
                                         [target(1), target(.5), target(.5)])
    assert weights == {'a': 2, 'b': 1}
    assert d['matched_target_count'] == 3


def test_outside_target_neutral():
    weights, d = assign_evidence_weights([cell('a', 0, 1)], [target(5)])
    assert weights == {'a': 1}
    assert d['unmatched_target_count'] == 1


def test_weighting_changes_ranking_but_not_definite_area():
    base = [cell('a', 0, 1), cell('b', 1, 2)]
    candidates = [
        {'candidate_id': 'one', 'coordinates': [0, 0], 'assessment': assessment([
            dict(base[0], proposed_local_state='pass'), dict(base[1], proposed_local_state='fail')])},
        {'candidate_id': 'two', 'coordinates': [0, 0], 'assessment': assessment([
            dict(base[0], proposed_local_state='fail'), dict(base[1], proposed_local_state='pass')])},
    ]
    comparison = {'candidates': candidates}
    assert rank_assessed_candidates(comparison)['ranked'][0]['id'] == 'one'
    result = rank_assessed_candidates(comparison, survey_targets=[target(1.5)])
    assert result['ranked'][0]['id'] == 'two'
    assert result['ranked'][0]['additional_local_area_m2'] == 100
    assert result['survey_weighting']['matched_target_count'] == 1


def test_unknown_existing_is_not_gain_and_partial_excluded():
    candidates = [
        {'candidate_id': 'unknown', 'coordinates': [0, 0],
         'assessment': assessment([cell('a', 0, 1, existing='unknown')])},
        {'candidate_id': 'partial', 'coordinates': [0, 0],
         'assessment': dict(assessment([cell('a', 0, 1)]), status='partial')},
    ]
    result = rank_assessed_candidates({'candidates': candidates}, survey_targets=[target(.5)])
    assert result['ranked'][0]['additional_local_area_m2'] == 0
    assert result['ranked'][0]['candidate_pass_over_unknown_area_m2'] == 100
    assert len(result['excluded']) == 1
