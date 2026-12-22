"""Phase 6 reproducible, non-RF release checks."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def load_script(name):
    path = ROOT / 'scripts' / name
    spec = importlib.util.spec_from_file_location(name[:-3], path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_screening_grid_comparison_is_bounded_and_conserves_area():
    bench = load_script('phase6_grid_benchmark.py')
    small = bench.benchmark('small', bench.AREAS['small'])
    wide = bench.benchmark('wide', bench.AREAS['wide'])
    assert small['legacy']['cell_size_m'] == small['consolidated']['cell_size_m']
    assert wide['consolidated']['cell_size_m'] > wide['legacy']['cell_size_m']
    assert wide['consolidated']['cell_count'] < wide['legacy']['cell_count']
    assert all(0 < r['consolidated']['cell_count'] <= 1000 for r in (small, wide))
    assert all(r['consolidated']['boundary_area_m2'] == r['legacy']['boundary_area_m2'] for r in (small, wide))


def test_planner_report_comparison_preserves_incomplete_and_avoids_rf_claims():
    compare = load_script('phase6_compare_planner_reports.py')
    before = {'assessment_summary': {'assessed_complete_options': 0,
              'incomplete': [{'status': 'partial'}], 'skipped': [],
              'terrain_work_units_consumed': 1999999},
              'screening_cell_size_m': 2000, 'recommendations': []}
    after = {'assessment_summary': {'assessed_complete_options': 3,
             'incomplete': [], 'skipped': [], 'terrain_work_units_consumed': 250000},
             'screening_cell_size_m': 3000, 'recommendations': [{'site_id': 'x'}]}
    report = compare.compare(before, after)
    assert report['baseline']['incomplete'] == 1
    assert report['consolidated']['recommendation_count'] == 1
    assert report['screening_resolution_changed'] is True
    assert 'not numerically equivalent' in report['caution']


def test_report_cli_rejects_non_planner_json(tmp_path):
    a = tmp_path / 'a.json'
    b = tmp_path / 'b.json'
    a.write_text('{}')
    b.write_text('{}')
    result = subprocess.run([sys.executable,
        str(ROOT / 'scripts/phase6_compare_planner_reports.py'),
        '--before', str(a), '--after', str(b)],
        capture_output=True, text=True)
    assert result.returncode != 0


def test_release_workflow_checks_javascript_and_container_http():
    workflow = (ROOT / '.github/workflows/docker-publish.yml').read_text()
    assert 'node --check static/js/reception-map.js' in workflow
    assert 'node --check static/js/repeater-planner.js' in workflow
    assert 'node --check static/js/tactical-inspector.js' in workflow
    assert 'scripts/smoke_crc_release.py' in workflow
    # Intel is always smoke tested; ARM is tested whenever it is published.
    assert "ARCHES: ${{ inputs.build_arm && 'amd64 arm64' || 'amd64' }}" in workflow
    assert 'for arch in $ARCHES' in workflow
    assert "platforms: ${{ inputs.build_arm && 'linux/amd64,linux/arm64' || 'linux/amd64' }}" in workflow
    assert workflow.index('name: Smoke test') < workflow.index('push: true')
    smoke = (ROOT / 'scripts/smoke_crc_release.py').read_text()
    assert "client.get('/health')" in smoke
    assert '/static/css/tactical-workbench.css' in smoke
    assert '/static/js/repeater-planner.js' in smoke
    assert 'client.get(path).status_code == 200' in smoke
    assert 'scripts/phase6_grid_benchmark.py' in workflow


def test_source_has_all_external_assets():
    html = (ROOT / 'templates/index.html').read_text()
    for path in ('css/tactical-workbench.css', 'js/reception-map.js',
                 'js/repeater-planner.js', 'js/tactical-inspector.js'):
        assert '/static/' + path in html
        assert (ROOT / 'static' / path).is_file()
