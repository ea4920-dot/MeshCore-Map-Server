from pathlib import Path

HTML = Path(__file__).resolve().parents[1] / "templates" / "index.html"


def test_connection_response_not_shadowed():
    from c3r1_ui_contracts import assert_contract
    assert_contract("backhaul")
