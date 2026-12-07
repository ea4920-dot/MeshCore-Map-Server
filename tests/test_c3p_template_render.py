from pathlib import Path
from jinja2 import Environment

TEMPLATE = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'


def test_c3_planner_template_renders_with_jinja():
    rendered = Environment().from_string(TEMPLATE.read_text(encoding='utf-8')).render()
    assert 'id="labView"' in rendered
    assert 'id="planButton"' in rendered
    assert 'src="/static/js/repeater-planner.js?v=consolidation-p4"' in rendered
    assert "fetch('/api/lab/plan/c3'" in (TEMPLATE.parents[1] / 'static/js/repeater-planner.js').read_text()
    assert 'id="stageBRun"' not in rendered
