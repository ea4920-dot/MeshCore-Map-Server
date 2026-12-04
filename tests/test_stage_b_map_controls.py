from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "index.html"


def test_map_toolbar_has_one_primary_planning_control():
    html = TEMPLATE.read_text(encoding="utf-8")

    assert 'id="quickPlanButton"' in html
    assert 'id="quickExploreLocations"' not in html
    assert 'id="stageCManualExplore"' in html
    assert 'id="stageBExplore"' in html


def test_manual_exploration_remains_available():
    html = TEMPLATE.read_text(encoding="utf-8")

    assert 'stageBExploreButton.addEventListener' in html
    assert 'stageBExploreButton.click();' in html
    assert "verification_mode:'fine_1km'" in html
