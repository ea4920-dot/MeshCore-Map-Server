from frontend_contract_source import combined_source
from pathlib import Path
from jinja2 import Environment


def test_map_polish_contract():
    source = combined_source()
    assert 'C3P_MAP_POLISH_V1' in source
    assert 'const DIRECTORY_MIN_ZOOM=12;' in source
    assert 'if(labMap.getZoom()<DIRECTORY_MIN_ZOOM)' in source
    assert 'const view=labMap.getBounds();' in source
    assert 'map-key-items' in source
    assert 'Map key</summary>' in source
    assert '<details id="mapLegend" aria-label="Map key">' in source
    assert 'stage_c3' not in source or "fetch('/api/lab/plan/c3'" in source
    Environment().parse(source)
