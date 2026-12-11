from pathlib import Path
from jinja2 import Environment
HTML=Path(__file__).resolve().parents[1]/'templates/index.html'
def test_full_site_inspection():
    from c3r1_ui_contracts import assert_contract
    assert_contract("local_coverage")
def test_uncertainty_and_separate_layers():
    from c3r1_ui_contracts import assert_contract
    assert_contract("uncertainty")
