"""D2-dev.4 regression: planner backhaul must use its own DOM helper."""

from frontend_contract_source import combined_source
from pathlib import Path
from jinja2 import Environment

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'

def test_backhaul_auth_uses_planner_dom_helper():
    source = combined_source()
    assert "const d2AuthToken=$('d2Token')?.value.trim()||'';" in source
    assert "const d2AuthToken=el('d2Token')" not in source
    assert "const $=id=>document.getElementById(id);" in source

def test_jinja_template_still_parses():
    Environment().parse(combined_source())
