from pathlib import Path

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'

def test_preliminary_markers_hidden_during_auto_planning():
    from c3r1_ui_contracts import assert_contract
    assert_contract("overlay")

def test_request_invalidation_and_fallback():
    from c3r1_ui_contracts import assert_contract
    assert_contract("stale")
