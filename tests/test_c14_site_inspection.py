from pathlib import Path
from jinja2 import Environment
HTML=Path(__file__).resolve().parents[1]/'templates/index.html'
def test_full_site_inspection():
 text=HTML.read_text(encoding='utf-8');Environment().parse(text)
 for needle in ('id="stageCSelectedSite"','stageCFinalSites.set(rank','stageCInspectRecommendation(rank)','/api/lab/coverage-assessment','/api/lab/connections','settings.proposed_repeater.coordinates=[site.lat,site.lon]','settings.cell_size_m=1000',"stageCOverlays.clear('coverage','connections','selectedConnection');"):
  assert needle in text
def test_uncertainty_and_separate_layers():
 text=HTML.read_text(encoding='utf-8')
 assert "cell.proposed_local_state!=='pass'" in text
 assert "result.computation_limits?.status==='not_reached'" in text
 assert 'connectivity not verified' in text
 assert 'stageCConnectionLayer' in text
