"""C3-F standalone benchmark wiring checks (not real RF integration)."""
from pathlib import Path
import ast

SCRIPT = Path(__file__).resolve().parents[1] / 'tools/benchmarks/benchmark_c3f.py'


def test_benchmark_syntax_and_entrypoint():
    source = SCRIPT.read_text(encoding='utf-8')
    tree = ast.parse(source)
    assert any(isinstance(node, ast.FunctionDef) and node.name == 'run' for node in tree.body)
    assert "if __name__=='__main__':" in source


def test_real_engine_is_called_and_bounded():
    source = SCRIPT.read_text(encoding='utf-8')
    for phrase in ('app.run_coverage_assessment(', 'create_terrain_work_budget(maximum=cap)',
                   'assess_candidate_pool(', 'geographic_exploration(', 'propose_candidate_pool(',
                   'total_seconds=total_seconds', 'max_total_work_units=total_work'):
        assert phrase in source


def test_comparison_does_not_change_public_endpoints():
    source = SCRIPT.read_text(encoding='utf-8')
    assert 'register_stage_b_search' not in source
    assert 'app.run(' not in source
    assert 'mode=ro' in source
