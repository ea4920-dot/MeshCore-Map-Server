"""Reconstruct frontend source for legacy regression contracts."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def combined_source():
    html = (ROOT / 'templates/index.html').read_text(encoding='utf-8')
    css = (ROOT / 'static/css/tactical-workbench.css').read_text(encoding='utf-8')

    css_ref = '<link rel="stylesheet" href="/static/css/tactical-workbench.css?v=consolidation-p4">'
    assert html.count(css_ref) == 1
    html = html.replace(css_ref, '<style>' + css + '</style>')

    for filename in (
        'reception-map.js',
        'repeater-planner.js',
        'tactical-inspector.js',
    ):
        ref = f'<script src="/static/js/{filename}?v=consolidation-p4"></script>'
        assert html.count(ref) == 1
        js = (ROOT / 'static/js' / filename).read_text(encoding='utf-8')
        html = html.replace(ref, '<script>' + js + '</script>')

    return html
