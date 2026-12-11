from pathlib import Path

HTML = Path(__file__).resolve().parents[1] / "templates" / "index.html"


def test_local_coverage_metrics_are_displayed():
    from c3r1_ui_contracts import assert_contract
    assert_contract("local_coverage")


def test_existing_uncertainty_is_preserved():
    from c3r1_ui_contracts import assert_contract
    assert_contract("uncertainty")
