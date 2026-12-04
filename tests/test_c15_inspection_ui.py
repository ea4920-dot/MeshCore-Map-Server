from pathlib import Path
from jinja2 import Environment

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'

def test_compact_site_overview_and_advanced_diagnostics():
    text = HTML.read_text(encoding='utf-8')
    Environment().parse(text)
    assert "details.className='stage-c-overview'" in text
    assert "advancedTitle.textContent='Advanced RF diagnostics'" in text
    assert "advancedBody.append(diagnostic)" in text
    assert 'JSON.stringify(result.cell_state_counts?.proposed_local||{})' not in text
    assert 'passed · ${rfCounts.fail??0} failed' in text

def test_nearby_connections_and_overlay_preserved():
    text = HTML.read_text(encoding='utf-8')
    assert "list.className='stage-c-nearby'" in text
    assert "stageCOverlays.clear('coverage','connections','selectedConnection');" in text
    assert "for(const link of nearbyRepeaters)" in text
    assert "if(connections.status==='fulfilled')" in text
    assert "stageCOverlays.clear();" in text
    assert "stageCSelectRecommendation(rank)" in text

def test_model_safeguards_remain():
    text = HTML.read_text(encoding='utf-8')
    assert "settings.proposed_repeater.coordinates=[site.lat,site.lon]" in text
    assert "if(cell.proposed_local_state!=='pass'||!cell.geometry)continue;" in text
    assert "complete?'Green cells show modelled RF passes only.'" in text
