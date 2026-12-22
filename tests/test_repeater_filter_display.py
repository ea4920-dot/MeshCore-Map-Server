"""The coverage map's repeater filter must stay readable with several choices."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "static/js/reception-map.js").read_text(encoding="utf-8")


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_selected_repeaters_have_distinct_stable_colours():
    palette = re.search(r"const palette=\[.*?\];", SOURCE).group()
    overlap = re.search(r"const OVERLAP_COLOR='[^']+'", SOURCE).group()
    colour = re.search(r"function repeaterColor\(key\)\{.*?\n\}", SOURCE, re.S).group()
    script = f"""{palette}{overlap};const slots=new Map(),selected=new Set();{colour}
    for(let i=0;i<8;i++)selected.add('k'+i);
    const first=[...selected].map(repeaterColor);
    selected.delete('k2');const kept=[...selected].map(repeaterColor);
    selected.add('new');const refilled=[...selected].map(repeaterColor);
    console.log(JSON.stringify({{first,kept,refilled,overlap:OVERLAP_COLOR}}));"""
    out = json.loads(subprocess.check_output(["node", "-e", script], text=True))
    assert len(set(out["first"])) == 8
    assert out["kept"] == out["first"][:2] + out["first"][3:]
    assert len(set(out["refilled"])) == 8
    assert out["overlap"] not in out["first"]


def test_overlap_rings_are_spaced_out():
    assert "OVERLAP_SPACING_PX" in SOURCE and "distanceTo(at)<OVERLAP_SPACING_PX" in SOURCE
    assert "radius:21" not in SOURCE


def test_development_stage_names_are_not_shown():
    pages = [ROOT / "templates/index.html", *(ROOT / "static/js").glob("*.js")]
    for page in pages:
        text = page.read_text(encoding="utf-8")
        text = re.sub(r"^\s*//.*$", "", text, flags=re.M)  # code comments are not shown
        assert not re.search(r"\b(D[1-4]|C3)\b", text), page.name
        assert "/ legacy" not in text, page.name


def test_totals_do_not_depend_on_zoom():
    assert "cellSize()" not in SOURCE
    assert "CELL_LAT" in SOURCE and "CELL_LON" in SOURCE


def test_changed_settings_clear_old_results():
    planner = (ROOT / "static/js/repeater-planner.js").read_text(encoding="utf-8")
    assert "for(const id of ['candidateGain','maxCandidateHeight'])$(id).addEventListener('change'" in planner
    assert "for(const id of ['manualSiteHeight','manualSiteGain'])$(id).addEventListener('change'" in planner


def test_maps_zoom_in_full_steps():
    for page in (ROOT / "static/js").glob("*.js"):
        assert "zoomSnap" not in page.read_text(encoding="utf-8"), page.name
