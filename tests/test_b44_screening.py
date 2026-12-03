"""Regression coverage for Stage B4.4 per-site screening status."""
from pathlib import Path
from stage_b_search_assessment import summarize_site_screening


def test_complete_all_fail_is_not_claimed_observed_dead_zone():
    result = summarize_site_screening({
        'status': 'available', 'computation_limits': {'status': 'not_reached'},
        'cells': [{'proposed_local_state': 'fail', 'area_m2': 100.0},
                  {'proposed_local_state': 'fail', 'area_m2': 200.0}],
    })
    assert result['proposed_cell_counts']['fail'] == 2
    assert result['proposed_area_m2']['fail'] == 300
    assert result['interpretation'] == 'all_sampled_cells_modelled_fail'


def test_unknown_and_unassessed_not_translated_to_fail():
    result = summarize_site_screening({
        'status': 'available', 'computation_limits': {'status': 'not_reached'},
        'cells': [{'proposed_local_state': 'unknown', 'area_m2': 50},
                  {'proposed_local_state': 'unassessed', 'area_m2': 60}],
    })
    assert result['proposed_cell_counts']['fail'] == 0
    assert result['interpretation'] == 'no_pass_with_unresolved_cells'


def test_incomplete_not_reported_as_modelled_failure():
    result = summarize_site_screening({
        'status': 'partial', 'computation_limits': {'status': 'work_budget_exhausted'},
        'cells': [{'proposed_local_state': 'fail', 'area_m2': 100}],
    })
    assert not result['assessment_complete']
    assert result['interpretation'] == 'incomplete_assessment'


def test_pass_area_counted_even_with_unknown_baseline():
    result = summarize_site_screening({
        'status': 'available', 'computation_limits': {'status': 'not_reached'},
        'cells': [{'proposed_local_state': 'pass', 'existing_state': 'unknown', 'area_m2': 200}],
    })
    assert result['proposed_cell_counts']['pass'] == 1
    assert result['proposed_area_m2']['pass'] == 200
    assert result['interpretation'] == 'modelled_local_pass_present'


def test_exploration_renderer_renders_screening_without_replacing_existing_metrics():
    html = (Path(__file__).resolve().parents[1] / 'templates' / 'index.html').read_text()
    assert 'diagnosticById.get(item.id)?.screening' in html
    assert 'No sampled RF cells passed' in html
    assert 'item.local_pass_area_m2' in html
    assert 'item.weighted_local_pass_area_m2' in html
