from pathlib import Path
HTML=Path(__file__).resolve().parents[1]/'templates'/'index.html'
def test_one_primary_results_panel():
    from c3r1_ui_contracts import assert_contract
    assert_contract("single_planner")
def test_uncertainty_and_fallback():
    from c3r1_ui_contracts import assert_contract
    assert_contract("failure")
