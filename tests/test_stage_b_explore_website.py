from pathlib import Path

HTML = Path(__file__).parents[1] / 'templates' / 'index.html'

def test_exploration_is_opt_in_and_does_not_replace_legacy_plan():
    from c3r1_ui_contracts import assert_contract
    assert_contract("single_planner")

def test_map_markers_and_incomplete_diagnostics():
    from c3r1_ui_contracts import assert_contract
    assert_contract("failure")
