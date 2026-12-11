from pathlib import Path
HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'

def test_internal_comparisons_hidden_but_retained():
    from c3r1_ui_contracts import assert_contract
    assert_contract("no_legacy")

def test_public_planning_still_requests_fine_mode():
    from c3r1_ui_contracts import assert_contract
    assert_contract("single_planner")
