"""Source-level guardrail for the C3-only primary UI transition."""

from frontend_contract_source import combined_source
from pathlib import Path


def test_primary_plan_button_calls_only_c3():
    text = combined_source()
    main = text.split(" $('planButton').onclick=async()=>{",1)[1].split('\n})();\n</script>',1)[0]
    assert "fetch('/api/lab/plan/c3'" in main
    assert "fetch('/api/lab/plan'" not in main
    assert 'stageBExploreButton.click()' not in main
    assert 'modelled' in text.lower()


def test_primary_ui_shows_c3_results():
    from c3r1_ui_contracts import assert_contract
    assert_contract("backhaul")


def test_backend_route_registered_once():
    text = Path('app.py').read_text()
    assert text.count('register_c3_planner(') == 1
    assert 'database_path=DB' in text
