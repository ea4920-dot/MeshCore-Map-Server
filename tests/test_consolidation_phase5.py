"""Phase 5: guard removal of unused deployment assets without weakening API tests."""
import importlib.util
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def load_audit():
    path = ROOT / 'scripts' / 'audit_runtime_dependencies.py'
    spec = importlib.util.spec_from_file_location('meshcore_dependency_audit', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_docker_has_complete_static_runtime_graph():
    result = load_audit().audit(ROOT)
    assert 'app' in result['runtime_modules']
    assert 'stage_c3_planner_endpoint' in result['runtime_modules']
    assert 'stage_c3_screening_policy' in result['runtime_modules']
    assert not result['missing_docker_modules']
    assert not result['non_runtime_docker_modules']


def test_legacy_pool_assessment_retained_for_tests_but_not_deployed():
    assert (ROOT / 'stage_c3_pool_assessment.py').is_file()
    assert 'stage_c3_pool_assessment' in load_audit().audit(ROOT)['not_imported_by_runtime']
    assert 'COPY stage_c3_pool_assessment.py' not in (ROOT / 'Dockerfile').read_text()


def test_stale_root_webpage_removed_without_changing_flask_template():
    assert not (ROOT / 'index.html').exists()
    assert (ROOT / 'templates/index.html').is_file()
    assert (ROOT / 'static/css/tactical-workbench.css').is_file()


def test_docker_context_excludes_only_development_material():
    text = (ROOT / '.dockerignore').read_text().splitlines()
    for name in ('tests/', 'browser_tests/', 'index.html', 'benchmark_c27.py', 'benchmark_c3o.py'):
        assert name in text
    assert 'static/' not in text and 'templates/' not in text


def test_runtime_audit_cli():
    result = subprocess.run([sys.executable, str(ROOT / 'scripts/audit_runtime_dependencies.py'), '--check'],
                            cwd=ROOT, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr + result.stdout
