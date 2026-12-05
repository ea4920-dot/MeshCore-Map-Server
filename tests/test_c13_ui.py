from pathlib import Path

HTML=Path(__file__).resolve().parents[1]/'templates'/'index.html'

def test_one_primary_map_action():
    from c3r1_ui_contracts import assert_contract
    assert_contract("single_planner")

def test_progress_and_failure_fallback():
    from c3r1_ui_contracts import assert_contract
    assert_contract("failure")

def test_map_sync_preserved():
    from c3r1_ui_contracts import assert_contract
    assert_contract("selection")
