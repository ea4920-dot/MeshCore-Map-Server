"""Source-level guardrail for the C3-only primary UI transition."""
from pathlib import Path


def test_primary_plan_button_calls_only_c3():
    text = Path('templates/index.html').read_text()
    main = text.split(" $('planButton').onclick=async()=>{",1)[1].split('\n})();\n</script>',1)[0]
    assert "fetch('/api/lab/plan/c3'" in main
    assert "fetch('/api/lab/plan'" not in main
    assert 'stageBExploreButton.click()' not in main
    assert 'modelled' in text.lower()


def test_primary_ui_shows_c3_results():
    text = Path('templates/index.html').read_text()
    assert 'id="c3PlannerResults"' in text
    assert 'id="c3PlannerSites"' in text
    assert 'backhaul not assessed' in text.lower()
    assert 'v0.6.0-test16' not in text


def test_backend_route_registered_once():
    text = Path('app.py').read_text()
    assert text.count('register_c3_planner(') == 1
    assert 'database_path=DB' in text
