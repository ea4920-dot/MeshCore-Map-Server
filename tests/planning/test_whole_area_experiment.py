from whole_area_experiment import compare_site_diversity


def test_selects_complementary_targets():
    candidates = [
        {'lat': 51.5, 'lon': -1.8, 'score': 95},
        {'lat': 51.5001, 'lon': -1.8, 'score': 94},
        {'lat': 51.5, 'lon': -1.6, 'score': 70},
    ]
    targets = [{'lat': 51.5, 'lon': -1.8, 'weight': 1}, {'lat': 51.5, 'lon': -1.6, 'weight': 1}]
    result = compare_site_diversity(candidates, targets, count=2, radius_km=3)
    assert [round(x['lon'], 1) for x in result['selections']] == [-1.8, -1.6]
    assert result['selections'][-1]['cumulative_survey_access_pct'] == 100


def test_no_targets_does_not_claim_coverage():
    result = compare_site_diversity([{'lat': 51.5, 'lon': -1.8}], [], count=1)
    assert result['selections'][0]['cumulative_survey_access_pct'] is None
    assert 'not predicted radio coverage' in result['warning']
