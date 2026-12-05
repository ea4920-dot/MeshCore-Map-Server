from pathlib import Path

HTML = Path(__file__).resolve().parents[1] / "templates" / "index.html"


def test_diversity_metrics_displayed():
    from c3r1_ui_contracts import assert_contract
    assert_contract("ranking")


def test_diversity_is_part_of_existing_results():
    from c3r1_ui_contracts import assert_contract
    assert_contract("weighting")


def test_existing_controls_preserved():
    from c3r1_ui_contracts import assert_contract
    assert_contract("no_legacy")
