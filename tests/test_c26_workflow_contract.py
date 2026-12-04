"""C2.6: protect the active 1 km flow while legacy dependencies are audited."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def test_primary_planner_requests_fine_1km():
    html = (ROOT / 'templates' / 'index.html').read_text(encoding='utf-8')
    assert "verification_mode:'fine_1km'" in html
    assert 'stageBExploreButton.click();' in html
    assert 'stageCUnifiedResults' in html


def test_endpoint_retains_explicit_resolution_contract():
    source = (ROOT / 'stage_b_search_endpoint.py').read_text(encoding='utf-8')
    assert "document.get('verification_mode', 'preliminary') == 'fine_1km'" in source
    assert "screening_cell_size_m = 1000 if fine_mode else max(requested_cell_size_m, 3000)" in source
    assert "if document.get('verification_mode', 'preliminary') not in ('preliminary', 'fine_1km')" in source


def test_fine_mode_preserves_independent_work_budgets_and_deadlines():
    source = (ROOT / 'stage_b_search_endpoint.py').read_text(encoding='utf-8')
    assert 'terrain_work_units if fine_mode else per_site_work' in source
    assert '(time.monotonic() + time_limit_seconds) if fine_mode else deadline' in source
    assert "assessment['max_path_evaluations'] if fine_mode else per_site_paths" in source


def test_legacy_comparison_is_advanced_not_main_recommendations():
    html = (ROOT / 'templates' / 'index.html').read_text(encoding='utf-8')
    assert 'id="stageBPairRun"' in html
    assert 'id="stageCUnifiedResults"' in html
    assert 'assessment.cell_size_m=Math.max(assessment.cell_size_m,3000)' in html
    assert html.count('stageBPairRun') >= 2
