import pytest
from stage_c3_antenna_gain import compare_gain


def fixture(terrain='terrain_clear', fresnel='sufficient_fresnel_clearance'):
    return {'backhaul_diagnostics': {'sites': [{'id': 'A', 'height_m': 8, 'paths': [{
        'name': 'Synthetic repeater', 'terrain_status': terrain,
        'fresnel_status': fresnel, 'repeater_evidence_tier': 'directory_only_no_match_in_scan',
        'rf_diagnostics': {'status': 'calculated',
            'radio_parameters': {'candidate': {'antenna_gain_dbi': 2.0, 'system_loss_db': 1.5}},
            'candidate_to_repeater': {'link_margin_db': -1},
            'repeater_to_candidate': {'link_margin_db': -2}}}]}]}}


def test_3_and_6_dbi_compare_with_fixed_existing_repeater():
    options = compare_gain(fixture())['sites'][0]['options']
    assert [o['paths'][0]['minimum_margin_db'] for o in options] == [0, 3]
    assert [o['screened_path_count'] for o in options] == [1, 1]


def test_fresnel_failure_stays_unqualified():
    options = compare_gain(fixture(fresnel='insufficient_fresnel_clearance'))['sites'][0]['options']
    assert all(o['screened_path_count'] == 0 for o in options)


def test_terrain_block_stays_unqualified():
    options = compare_gain(fixture(terrain='terrain_blocked'))['sites'][0]['options']
    assert all(o['screened_path_count'] == 0 for o in options)


def test_no_backhaul_report_rejected():
    with pytest.raises(ValueError, match='backhaul_diagnostics'):
        compare_gain({})


def test_invalid_gain_rejected():
    with pytest.raises(ValueError):
        compare_gain(fixture(), gains=[3, float('nan')])


def test_original_report_is_unchanged():
    original = fixture()
    compare_gain(original)
    assert original['backhaul_diagnostics']['sites'][0]['paths'][0]['rf_diagnostics']['radio_parameters']['candidate']['antenna_gain_dbi'] == 2
