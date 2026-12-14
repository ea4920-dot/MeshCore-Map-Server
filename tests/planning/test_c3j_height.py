from benchmark_c3j_height import apply_height, summarize


def test_height_changes_both_candidate_inputs_only():
    source = {'planning': {'candidate_height_m': 8, 'existing_height_m': 10, 'area': {'south': 1},
                           'rf_configuration': {'frequency_mhz': 869}},
              'assessment': {'proposed_repeater': {'antenna_height_m': 8}, 'cell_size_m': 1000}}
    changed = apply_height(source, 12)
    assert changed['planning']['candidate_height_m'] == 12
    assert changed['assessment']['proposed_repeater']['antenna_height_m'] == 12
    assert changed['planning']['existing_height_m'] == 10
    assert changed['planning']['rf_configuration'] == source['planning']['rf_configuration']
    assert source['planning']['candidate_height_m'] == 8


def test_summary_keeps_fresnel_and_margin_separate():
    site = {'id': 'x', 'lat': 1, 'lon': 2, 'marginal_modelled_local_area_m2': 1000000,
            'weighted_marginal_area_m2_equivalent': 1200000}
    coverage = {'comparison': {'experimental_pool': {'selected': [site], 'assessed_count': 1,
               'complete_count': 1, 'incomplete': [], 'skipped': [], 'elapsed_seconds': 0.1,
               'terrain_work_units_consumed': 5}}}
    paths = [
        {'terrain_status': 'terrain_clear', 'fresnel_status': 'sufficient_fresnel_clearance',
         'rf_diagnostics': {'status': 'calculated', 'minimum_bidirectional_margin_db': 5}},
        {'terrain_status': 'terrain_clear', 'fresnel_status': 'insufficient_fresnel_clearance',
         'rf_diagnostics': {'status': 'calculated', 'minimum_bidirectional_margin_db': 20}},
        {'terrain_status': 'terrain_blocked', 'fresnel_status': 'geometric_los_blocked',
         'rf_diagnostics': {'status': 'calculated', 'minimum_bidirectional_margin_db': 50}},
    ]
    backhaul = {'comparison': {'experimental_pool': {'sites': [{'id': 'x', 'paths': paths}]}}}
    result = summarize(coverage, backhaul)['experimental_pool']['sites'][0]
    assert result['terrain_clear_paths'] == 2
    assert result['fresnel_sufficient_paths'] == 1
    assert result['rf_calculated_paths'] == 3
    assert result['screened_paths_with_nonnegative_margin'] == 1
    assert result['backhaul_verified'] is False
