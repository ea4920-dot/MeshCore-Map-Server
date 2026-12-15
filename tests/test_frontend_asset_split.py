"""Phase 4: external frontend assets load in order and retain all original code."""
from html.parser import HTMLParser
from pathlib import Path
import re
import shutil
import subprocess
from jinja2 import Environment
from frontend_contract_source import combined_source

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / 'templates/index.html'
CSS = ROOT / 'static/css/tactical-workbench.css'
SCRIPTS = ('reception-map.js', 'repeater-planner.js', 'tactical-inspector.js')

class IDs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
    def handle_starttag(self, tag, attrs):
        self.ids.extend(v for k, v in attrs if k == 'id')


def test_external_assets_and_script_order():
    html = HTML.read_text()
    Environment().parse(html)
    assert '<style>' not in html and re.search(r'<script>\s*[^<]', html) is None
    assert len(re.findall(
        r'/static/css/tactical-workbench\.css\?v=[^"]+', html
    )) == 1
    positions = []
    for filename in SCRIPTS:
        matches = list(re.finditer(
            r'/static/js/' + re.escape(filename) + r'\?v=[^"]+',
            html
        ))
        assert len(matches) == 1
        positions.append(matches[0].start())
    assert positions == sorted(positions)
    assert html.index('leaflet@1.9.4/dist/leaflet.js') < positions[0]
    assert all((ROOT / 'static/js' / f).is_file() for f in SCRIPTS)
    assert CSS.is_file()


def test_markup_ids_and_layout_preserved():
    html = HTML.read_text()
    ids = IDs()
    ids.feed(html)
    assert len(ids.ids) == len(set(ids.ids))
    assert len(ids.ids) >= 87
    for key in ('mapView','labView','labMap','plannerSidebar','plannerCoverageCompare',
                'compareShowExisting','compareShowOverlap','compareShowWardrive'):
        assert key in ids.ids
    css = CSS.read_text()
    assert 'height: 100dvh' in css
    assert 'grid-template-rows: minmax(0, 55fr) minmax(0, 45fr)' in css


def test_reconstructed_contract_source_has_full_logic():
    text = combined_source()
    # Preserve the runtime reconstruction contract, not an obsolete exact SHA.
    assert '<style>' in text and 'id="coveragePeriod"' in text
    assert 'id="showOtherEvidence"' in text
    for name in SCRIPTS:
        assert (ROOT / 'static/js' / name).read_text() in text
    assert "fetch('/api/lab/plan/c3'" in text
    assert "fetch('/api/lab/coverage-assessment'" in text
    assert "fetch('/api/d3/coverage-confidence'" in text
    assert 'function compareClassify(cell)' in text
    assert 'const d3ConfidenceLayer=L.layerGroup().addTo(map)' in text


def test_scripts_parse_as_independent_classic_scripts():
    if not shutil.which('node'):
        import pytest
        pytest.skip('Node.js unavailable')
    for name in SCRIPTS:
        p = ROOT / 'static/js' / name
        result = subprocess.run(['node', '--check', str(p)], capture_output=True, text=True)
        assert result.returncode == 0, f'{name}: {result.stderr}'


def test_flask_static_assets_served():
    import pytest
    Flask = pytest.importorskip('flask').Flask
    app = Flask('phase4-assets', static_folder=str(ROOT / 'static'))
    client = app.test_client()
    for name in ('css/tactical-workbench.css', *(f'js/{x}' for x in SCRIPTS)):
        result = client.get('/static/' + name)
        assert result.status_code == 200
        assert len(result.data) > 500


def test_docker_copies_static_assets():
    docker = (ROOT / 'Dockerfile').read_text()
    assert 'COPY static ./static' in docker
