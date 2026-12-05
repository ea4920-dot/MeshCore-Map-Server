from pathlib import Path
HTML=Path(__file__).resolve().parents[1]/'templates'/'index.html'
def test_final_site_coordinates_drive_both_assessments():
    from c3r1_ui_contracts import assert_contract
    assert_contract("site_coords")
def test_terrain_details_visible_and_clickable():
    from c3r1_ui_contracts import assert_contract
    assert_contract("terrain")
def test_preliminary_markers_not_mixed_with_final():
    from c3r1_ui_contracts import assert_contract
    assert_contract("overlay")
