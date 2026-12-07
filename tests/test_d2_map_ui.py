"""D2-dev.3 map-only UI contracts; no production data."""

from frontend_contract_source import combined_source
from pathlib import Path
import re
import shutil
import subprocess

HTML = Path(__file__).resolve().parents[1] / 'templates/index.html'


def test_confirmation_is_on_reception_map_only():
    text = combined_source()
    reception = text.split('<main id="mapView">', 1)[1].split('</main>', 1)[0]
    planner = text.split('<section id="labView"', 1)[1].split('<script src=', 1)[0]
    assert 'id="d2MapPanel"' in reception
    assert 'id="d2HeardLayer"' in reception
    assert 'id="d2Open"' in reception
    assert 'id="d2PickNotice"' in reception
    assert 'd2MapPanel' not in planner
    assert 'd2LocationsPanel' not in text


def test_heard_only_no_unprompted_scan():
    text = combined_source()
    script = text.split('// D2-dev.3:', 1)[1]
    assert "if(!el('d2HeardLayer').checked)return;" in script
    assert 'e.likely_packet_count>0' in script
    assert "if(!selectedKeys.size&&!el('session').value&&state.loaded)" in script
    assert 'data.repeaters||[]' in script
    assert "el('d2Load').addEventListener('click'" in script
    assert 'await reload()' in script
    assert 'window.d2MapUI={renderMarkers}' in script
    assert 'localStorage.setItem' not in script
    assert 'sessionStorage.setItem' not in script
    assert "map.on('click'" in script
    assert "evidence(state.selectedKey)?.eligible_for_location_confirmation" in script


def test_user_reported_not_direct_rf_verification():
    text = combined_source()
    assert 'Likely last-hop is not verified direct reception.' in text
    assert 'Original directory coordinates are preserved.' in text
    assert 'RF connectivity remains unverified.' in text
    assert "'/api/d2/location-candidates'" in text
    assert "'/api/d2/locations/confirm'" in text
    assert "'/api/d2/locations/withdraw'" in text


def test_inline_javascript_syntax(tmp_path):
    if not shutil.which('node'):
        import pytest
        pytest.skip('Node.js not installed')
    text = combined_source()
    scripts = re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>', text, re.S)
    assert scripts
    for i, script in enumerate(scripts):
        if not script.strip():
            continue
        target = tmp_path / f'inline-{i}.js'
        target.write_text(script)
        subprocess.run(['node', '--check', str(target)], check=True, capture_output=True, text=True)


def test_d2_map_template_parses_with_jinja():
    from jinja2 import Environment
    Environment().parse(combined_source())
