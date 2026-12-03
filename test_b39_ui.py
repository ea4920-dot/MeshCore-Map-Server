from pathlib import Path

HTML = Path(__file__).resolve().parent / "templates" / "index.html"


def test_b39_layout_and_controls():
    text = HTML.read_text(encoding="utf-8")

    # Check the installed B3.9 stylesheet.
    assert "Stage B3.9: unified typography" in text
    assert "#labView #plannerSidebar" in text
    assert "grid-template-columns:minmax(0,1fr) minmax(0,1fr)" in text
    assert "#labView #plannerSidebar #candidatePanel" in text
    assert "#labView #plannerSidebar #coverageGainPanel" in text

    # Check responsive layout and controls.
    assert "@media(max-width:" in text

    for element_id in (
        "candidatePanel",
        "coverageGainPanel",
        "stageBRecommendations",
        "stageBPairPanel",
        "stageBPairShowDifference",
    ):
        assert f'id="{element_id}"' in text
