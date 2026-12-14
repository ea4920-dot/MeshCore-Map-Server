"""Reconstruct frontend source for legacy regression contracts."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]


def combined_source():
    html = (ROOT / 'templates/index.html').read_text(encoding='utf-8')
    css = (ROOT / 'static/css/tactical-workbench.css').read_text(
        encoding='utf-8'
    )

    css_ref = (
        r'<link rel="stylesheet" '
        r'href="/static/css/tactical-workbench\.css\?v=[^"]+">'
    )
    html, count = re.subn(
        css_ref, lambda _: '<style>' + css + '</style>', html
    )
    assert count == 1, "Expected exactly one stylesheet reference"

    for filename in (
        'reception-map.js',
        'repeater-planner.js',
        'tactical-inspector.js',
    ):
        ref = (
            r'<script src="/static/js/'
            + re.escape(filename)
            + r'\?v=[^"]+"></script>'
        )
        js = (ROOT / 'static/js' / filename).read_text(
            encoding='utf-8'
        )
        html, count = re.subn(
            ref, lambda _: '<script>' + js + '</script>', html
        )
        assert count == 1, f"Expected exactly one reference: {filename}"

    return html
