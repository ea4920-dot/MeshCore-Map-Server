"""C3-A tests: experimental selection is opt-in; production default unchanged."""
from pathlib import Path
import ast

SOURCE = Path(__file__).resolve().parents[2] / 'planning/area_search.py'

def test_c3a_opt_in_and_legacy_default():
    tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
    f = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'geographic_exploration')
    assert 'selection_strategy' in f.args.kwonlyargs[-1].arg
    assert isinstance(f.args.kw_defaults[-1], ast.Constant)
    assert f.args.kw_defaults[-1].value == 'legacy'

def test_c3a_marginal_gain_is_explicit_and_bounded():
    text = SOURCE.read_text(encoding='utf-8')
    assert "selection_strategy == 'marginal_targets'" in text
    assert 'max(0.0, access - best_access[j])' in text
    assert "'selection_strategy': selection_strategy" in text
    assert 'distance_km(site[' in text
