from pathlib import Path
from jinja2 import Environment

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'

def test_compact_site_overview_and_advanced_diagnostics():
    from c3r1_ui_contracts import assert_contract
    assert_contract("local_coverage")

def test_nearby_connections_and_overlay_preserved():
    from c3r1_ui_contracts import assert_contract
    assert_contract("backhaul")

def test_model_safeguards_remain():
    from c3r1_ui_contracts import assert_contract
    assert_contract("no_unverified_pass")
