from pathlib import Path

HTML = Path(__file__).resolve().parents[1] / "templates" / "index.html"


def test_local_coverage_metrics_are_displayed():
    text = HTML.read_text(encoding="utf-8")

    assert "item.local_pass_area_m2" in text
    assert "item.weighted_local_pass_area_m2" in text
    assert "local RF pass:" in text
    assert "wardriving-weighted local:" in text


def test_existing_uncertainty_is_preserved():
    text = HTML.read_text(encoding="utf-8")

    assert "existing unknown:" in text
    assert "(not verified)" in text
    assert "not a confirmed failure" in text
