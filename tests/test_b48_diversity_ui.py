from pathlib import Path

HTML = Path(__file__).resolve().parents[1] / "templates" / "index.html"


def test_diversity_metrics_displayed():
    text = HTML.read_text(encoding="utf-8")

    assert "item.distinct_from_higher_ranked_area_m2" in text
    assert "item.shared_with_higher_ranked_area_m2" in text
    assert "item.weighted_distinct_area_m2" in text
    assert "Distinct local coverage:" in text
    assert "Not combined-network gain." in text


def test_diversity_is_part_of_existing_results():
    text = HTML.read_text(encoding="utf-8")

    assert "function stageBExploreRender(output)" in text
    assert "label.append(head,detail,diversity,summary)" in text
    assert "label.append(head,detail,diversity)" in text


def test_existing_controls_preserved():
    text = HTML.read_text(encoding="utf-8")

    assert 'id="stageBExploreResults"' in text
    assert 'id="stageBAutomatic"' in text
    assert "stageBExploreButton.click();" in text
