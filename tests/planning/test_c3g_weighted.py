from stage_c3_pool_assessment import assess_candidate_pool


def cell(cid, west, state):
    return {'cell_id': cid, 'area_m2': 1000000, 'proposed_local_state': state,
            'existing_state': 'unknown', 'geometry': {'type': 'MultiPolygon',
            'coordinates': [[[[west, 51], [west+.01, 51], [west+.01, 51.01],
                              [west, 51.01], [west, 51]]]]}}


def test_weak_evidence_changes_marginal_ranking():
    pool = [{'id': 'A', 'lat': 51.005, 'lon': -1.995},
            {'id': 'B', 'lat': 51.005, 'lon': -1.975}]
    settings = {'cell_size_m': 1000, 'proposed_repeater': {}}
    def runner(req, **kwargs):
        is_a = req['proposed_repeater']['coordinates'][1] == -1.995
        return {'status': 'available', 'computation_limits': {'status': 'not_reached'},
                'terrain_work_units_consumed': 10,
                'cells': [cell('one', -2.0, 'pass' if is_a else 'fail'),
                          cell('two', -1.98, 'fail' if is_a else 'pass')]}
    common = dict(max_sites=2, top_n=2, total_seconds=10)
    no_evidence = assess_candidate_pool(pool, settings, runner, **common)
    assert no_evidence['selected'][0]['id'] == 'B'  # deterministic tie-break
    targets = [{'lat': 51.005, 'lon': -1.995, 'weight': 1.0, 'category': 'weak'}]
    weighted = assess_candidate_pool(pool, settings, runner, evidence_targets=targets, **common)
    assert weighted['selected'][0]['id'] == 'A'
    assert weighted['selected'][0]['weighted_marginal_area_m2_equivalent'] == 2000000
    assert weighted['selected'][0]['marginal_modelled_local_area_m2'] == 1000000
    assert weighted['evidence_diagnostics']['matched_weak_targets'] == 1


def test_incomplete_assessments_never_selected():
    pool = [{'id': 'A', 'lat': 51.005, 'lon': -1.995}]
    def incomplete(req, **kwargs):
        return {'status': 'incomplete', 'computation_limits': {'status': 'reached'},
                'terrain_work_units_consumed': 0, 'cells': []}
    result = assess_candidate_pool(pool, {'cell_size_m': 1000}, incomplete,
                                   evidence_targets=[])
    assert not result['selected']
    assert result['complete_count'] == 0
