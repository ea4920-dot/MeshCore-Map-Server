from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "index.html"


def test_map_toolbar_has_one_primary_planning_control():
    from c3r1_ui_contracts import assert_contract
    assert_contract("single_planner")


def test_manual_exploration_remains_available():
    from c3r1_ui_contracts import assert_contract
    assert_contract("manual_bounds")
