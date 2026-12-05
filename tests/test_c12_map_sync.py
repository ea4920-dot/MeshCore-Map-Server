from pathlib import Path
HTML=Path(__file__).resolve().parents[1]/'templates'/'index.html'
def test_single_ranked_map_layer():
    from c3r1_ui_contracts import assert_contract
    assert_contract("selection")
def test_preliminary_markers_opt_in():
    from c3r1_ui_contracts import assert_contract
    assert_contract("overlay")
