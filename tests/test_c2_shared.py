from pathlib import Path
HTML=Path(__file__).resolve().parents[1]/'templates'/'index.html'
def test_shared_leaflet_rendering():
    from c3r1_ui_contracts import assert_contract
    assert_contract("local_coverage")
