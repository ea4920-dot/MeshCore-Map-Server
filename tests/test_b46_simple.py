from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def test_fine_mode_uses_same_resolution_for_all_sites():
    source = (ROOT / 'stage_b_search_endpoint.py').read_text()
    assert "screening_cell_size_m = 1000 if fine_mode" in source
    assert "if fine_mode else per_site_work" in source
    assert "if fine_mode else deadline" in source
    assert "'verification_mode': 'fine_1km'" in source

def test_one_click_fine_ranking_is_requested():
    html = (ROOT / 'templates' / 'index.html').read_text()
    assert "verification_mode:'fine_1km'" in html
    assert 'stageBExploreButton.click();' in html
    assert 'Checking up to five sites at 1 km' in html
