from pathlib import Path
from jinja2 import Environment

HTML = Path(__file__).resolve().parent / "templates" / "index.html"


def test_b39_layout_and_controls():
    text = HTML.read_text(encoding="utf-8")

    # The Flask template must compile.
    Environment().parse(text)

    # Essential planner controls must remain available.
    for element_id in (
        "coverageSettingsPanel",
        "plannerMapPanel",
        "plannerMetrics",
        "candidatePanel",
        "coverageGainPanel",
        "stageBRecommendations",
        "stageBPairPanel",
        "stageBPairShowDifference",
        "expertSettings",
    ):
        assert f'id="{element_id}"' in text

    # Check the actual document order.
    ordered_ids = (
        "coverageSettingsPanel",
        "plannerMapPanel",
        "plannerMetrics",
        "candidatePanel",
        "coverageGainPanel",
        "stageBRecommendations",
        "expertSettings",
    )

    positions = [
        text.index(f'id="{element_id}"')
        for element_id in ordered_ids
    ]

    assert positions == sorted(positions), (
        "Planner sections are not in the expected HTML order"
    )

    # The interface must include responsive styling.
    assert "@media(max-width:" in text
