from pathlib import Path

HTML = Path(__file__).resolve().parents[1] / "templates" / "index.html"


def test_exploration_displays_weighted_ranking():
    text = HTML.read_text(encoding="utf-8")

    assert "output.ranking?.survey_weighting" in text
    assert "weighting.matched_target_count" in text
    assert "weighting.weighted_cell_count" in text
    assert "item.weighted_weak_area_gain_m2" in text
    assert "evidence-weighted gain:" in text


def test_exploration_preserves_uncertainty():
    text = HTML.read_text(encoding="utf-8")

    assert "existing unknown:" in text
    assert "(not verified)" in text
    assert "not a confirmed failure" in text


def test_original_planner_remains_available():
    text = HTML.read_text(encoding="utf-8")

    assert "fetch('/api/lab/plan'" in text
    assert "fetch('/api/lab/stage-b/explore'" in text
    assert "stageBExploreLayer=L.layerGroup()" in text
