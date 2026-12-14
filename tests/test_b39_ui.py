from pathlib import Path
from jinja2 import Environment

HTML = Path(__file__).resolve().parents[1] / "templates" / "index.html"


def test_b39_layout_and_controls():
    from c3r1_ui_contracts import assert_document_structure, assert_contract
    assert_document_structure()
    assert_contract("mobile")
