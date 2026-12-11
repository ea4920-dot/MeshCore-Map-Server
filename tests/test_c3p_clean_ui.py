"""The public page has one C3-powered planning workflow, not hidden legacy planners."""

from frontend_contract_source import combined_source
from html.parser import HTMLParser
from collections import Counter
from pathlib import Path

HTML = Path(__file__).resolve().parents[1] / 'templates' / 'index.html'


class _IDs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if 'id' in attributes:
            self.ids.append(attributes['id'])


def test_public_planner_is_single_c3_workflow():
    text = combined_source()
    assert "fetch('/api/lab/plan/c3'" in text
    assert "fetch('/api/lab/stage-b/" not in text
    assert "fetch('/api/lab/plan'" not in text
    assert 'stageBRecommendations' not in text
    assert 'candidatePanel' not in text
    assert 'stageCUnifiedResults' not in text
    assert 'Original site' not in text
    assert 'experimental' not in text.lower()


def test_reception_map_and_planning_map_are_both_present():
    text = combined_source()
    parser = _IDs()
    parser.feed(text)
    assert not [name for name, count in Counter(parser.ids).items() if count > 1]
    assert {'map', 'mapView', 'labView', 'labMap', 'mapTab', 'labTab',
            'search', 'session', 'planButton', 'c3PlannerSites'} <= set(parser.ids)
    assert 'renderSelected();' in text
    assert "fetch('/api/coverage?'" in text
    assert 'labMap.invalidateSize()' in text


def test_antenna_choices_and_screening_uncertainty_are_explicit():
    text = combined_source()
    assert '<option value="3" selected>3 dBi omni</option>' in text
    assert '<option value="6">6 dBi omni</option>' in text
    assert "fetch('/api/lab/coverage-assessment'" in text
    assert "cell.proposed_local_state!=='pass'" in text
    assert 'backhaul' in text.lower()
    assert 'not confirmed reception or connectivity' in text.lower()


def test_failed_requests_and_stale_responses_are_handled():
    text = combined_source()
    assert 'current!==runId' in text
    assert 'version!==inspectionId' in text
    assert 'if(!response.ok)throw Error' in text
    assert 'Planning unavailable:' in text
    assert 'RF inspection unavailable:' in text
