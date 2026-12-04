from pathlib import Path

HTML = Path(__file__).resolve().parents[1] / "templates" / "index.html"


def test_connection_response_not_shadowed():
    text = HTML.read_text(encoding="utf-8")

    assert "if(connections.status==='fulfilled')" in text
    assert "const nearbyRepeaters=[...(result.connections||[])]" in text
    assert "for(const link of nearbyRepeaters)" in text

    assert "const connections=[...(result.connections||[])]" not in text
