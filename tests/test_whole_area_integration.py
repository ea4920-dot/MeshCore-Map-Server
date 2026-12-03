from pathlib import Path
from jinja2 import Environment

def test_comparison_is_non_destructive():
    source = Path(__file__).resolve().parents[1].joinpath('repeater_planner.py').read_text()
    assert '"candidates": selected,' in source
    assert '"whole_area_comparison": whole_area_comparison,' in source
    assert 'compare_site_diversity(' in source

def test_comparison_ui_template_compiles():
    html = Path(__file__).resolve().parents[1].joinpath('templates/index.html').read_text()
    Environment().parse(html)
    assert 'id="wholeAreaShowMarkers"' in html
    assert 'renderWholeAreaComparison(result)' in html
