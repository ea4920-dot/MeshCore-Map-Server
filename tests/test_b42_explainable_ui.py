from pathlib import Path

HTML = Path(__file__).resolve().parents[1] / "templates" / "index.html"


def test_exploration_displays_weighted_ranking():
    from c3r1_ui_contracts import assert_contract
    assert_contract("weighting")


def test_exploration_preserves_uncertainty():
    from c3r1_ui_contracts import assert_contract
    assert_contract("uncertainty")


def test_original_planner_remains_available():
    from c3r1_ui_contracts import assert_contract
    assert_contract("single_planner")
