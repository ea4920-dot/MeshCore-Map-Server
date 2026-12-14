from pathlib import Path
from jinja2 import Environment
from html.parser import HTMLParser

HTML = Path(__file__).resolve().parents[2] / 'templates' / 'index.html'

class LayoutParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'id' in attrs:
            self.ids.append(attrs['id'])

def test_structural_layout():
    from c3r1_ui_contracts import assert_document_structure, assert_contract
    assert_document_structure()
    assert_contract("mobile")
