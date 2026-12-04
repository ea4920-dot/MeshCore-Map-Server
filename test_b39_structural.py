from pathlib import Path
from jinja2 import Environment
from html.parser import HTMLParser

HTML = Path(__file__).resolve().parent / 'templates' / 'index.html'

class LayoutParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'id' in attrs:
            self.ids.append(attrs['id'])

def test_structural_layout():
    text = HTML.read_text(encoding='utf-8')
    Environment().parse(text)
    parsed = LayoutParser()
    parsed.feed(text)
    ids = parsed.ids
    order = ['coverageSettingsPanel','plannerMapPanel','stageAMetricsHeading',
             'plannerMetrics','plannerSidebar','candidatePanel','coverageGainPanel',
             'observedRepeatersPanel','wholeAreaPanel','stageBRecommendations',
             'plannerDiagnosticsPanel','plannerLimitations','expertSettings']
    assert [ids.index(item) for item in order] == sorted(ids.index(item) for item in order)
    assert len(ids) == len(set(ids))
    assert 'Stage B3.9 structural layout' in text
    assert '#labView #plannerLayout{display:flex;flex-direction:column' in text
    assert '#labView #plannerSidebar{display:flex;flex-direction:column' in text
    assert 'id="stageBPairShowDifference"' in text
    assert 'id="quickPlanButton"' in text
    assert 'id="stageCManualExplore"' in text
    assert 'id="quickExploreLocations"' not in text
