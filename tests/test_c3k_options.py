from benchmark_c3k import analyse


def _site(id, lat, height_score, paths):
    return {'id': id, 'lat': lat, 'lon': -1.7,
            'weighted_marginal_area_m2_equivalent': height_score,
            'marginal_modelled_local_area_m2': height_score,
            'screened_paths_with_nonnegative_margin': paths,
            'fresnel_sufficient_paths': paths}


def test_prefer_lower_height_within_five_percent_of_best():
    data = {'results': [
        {'candidate_antenna_height_m': 8, 'comparison': {'experimental_pool': {'sites': [_site('a', 51.5, 96, 1)]}}},
        {'candidate_antenna_height_m': 12, 'comparison': {'experimental_pool': {'sites': [_site('a', 51.5, 100, 2)]}}},
    ]}
    option = analyse(data)['selection']['experimental_pool']['site_height_options'][0]
    assert option['height_m'] == 8
    assert option['minimum_tested_height_with_screened_path_m'] == 8


def test_backhaul_filter_excludes_unscreened_sites():
    data = {'results': [{'candidate_antenna_height_m': 8, 'comparison': {'original_five': {'sites': [_site('a', 51.5, 100, 0), _site('b', 51.6, 50, 1)]}}}]}
    options = analyse(data, require_screened_path=True)['selection']['original_five']['site_height_options']
    assert len(options) == 1 and options[0]['lat'] == 51.6


def test_no_mixed_height_coverage_sum():
    data = {'results': [{'candidate_antenna_height_m': 8, 'comparison': {'original_five': {'sites': [_site('a', 51.5, 100, 1)]}}}]}
    report = analyse(data)
    assert 'total_distinct_modelled_area_m2' not in report['selection']['original_five']
    assert 'not a joint mixed-height optimum' in ' '.join(report['limitations'])
