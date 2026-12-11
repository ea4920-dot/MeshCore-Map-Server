from pathlib import Path

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'

def test_all_terrain_paths_and_selected_path_layers_are_separate():
    from c3r1_ui_contracts import assert_contract
    assert_contract("paths")

def test_selected_site_coordinates_and_coverage_preserved():
    from c3r1_ui_contracts import assert_contract
    assert_contract("site_coords")
