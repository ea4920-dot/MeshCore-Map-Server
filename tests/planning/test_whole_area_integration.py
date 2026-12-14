from pathlib import Path
from jinja2 import Environment

def test_comparison_is_non_destructive():
    source = Path(__file__).resolve().parents[2].joinpath('planning/repeater_planner.py').read_text()
    assert '"candidates": selected,' in source
    assert '"whole_area_comparison": whole_area_comparison,' in source
    assert 'compare_site_diversity(' in source

def test_comparison_ui_template_compiles():
    from c3r1_ui_contracts import assert_contract
    assert_contract("single_planner")
