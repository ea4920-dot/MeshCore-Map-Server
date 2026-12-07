"""C3-P combined recommendations and backhaul presentation contract."""

from frontend_contract_source import combined_source
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT.joinpath("templates/index.html")
SERVICE = ROOT / "stage_c3_assessment_service.py"

def test_recommendations_hotfix_is_present():
    source = combined_source()
    service = SERVICE.read_text()
    assert "No complete RF site-height assessments" in source
    assert "No recommendations available" in source
    assert "for height in sorted(heights, reverse=True):" in service
    from stage_c3_screening_policy import target_screening_cells
    assert target_screening_cells(180) == 180
    assert target_screening_cells(181) == 72
    assert "target_screening_cells(approx_area_km2)" in service

def test_numbered_markers_are_compact():
    text = combined_source()
    assert "iconSize:[26,26],iconAnchor:[13,13]" in text
    # Verify geometry, not obsolete minified CSS formatting.
    import re
    match = re.search(r"\.c3-ranked-pin\s*\{([^}]*)\}", text)
    assert match, "Ranked candidate marker CSS missing"
    css = match.group(1)
    assert re.search(r"\bwidth:\s*26px\s*;", css)
    assert re.search(r"\bheight:\s*26px\s*;", css)
    assert "background: var(--signal)" in css
    assert "color: var(--signal-ink)" in css

def test_paths_are_bounded_in_display_not_assessment():
    text = combined_source()
    assert "valid.slice(0,5)" in text
    assert "showAllConnectionPaths" in text
    assert "weight:1.5,opacity:.65" in text
    assert "for(const p of paths){" in text
    assert "drawBackhaulPaths()" in text
    assert "RF margin unavailable" in text

def test_backhaul_popup_displays_status():
    text = combined_source()
    assert "theoretical screened paths at" in text
    assert "chosenMarker.setPopupContent(" in text
    assert "siteMarkers.set(Number(site.rank),pin)" in text
    assert "unverified" in text

def test_existing_map_and_backend_remain():
    text = combined_source()
    for token in ('C3P_MAP_POLISH_V1','DIRECTORY_MIN_ZOOM=12',
                  "fetch('/api/lab/plan/c3'", "fetch('/api/lab/c3/backhaul'",
                  "fetch('/api/lab/coverage-assessment'","id=\"mapLegend\""):
        assert token in text

def test_template_parses():
    from jinja2 import Environment
    Environment().parse(combined_source())
