"""Coverage crossover UI contracts (no RF model changes)."""

from frontend_contract_source import combined_source
from html.parser import HTMLParser
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / 'templates' / 'index.html'


class Ids(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []

    def handle_starttag(self, tag, attrs):
        self.ids.extend(value for key, value in attrs if key == 'id')


def test_controls_and_ids_unique():
    html = combined_source()
    ids = Ids()
    ids.feed(html)
    assert len(ids.ids) == len(set(ids.ids))
    for item in ('mapView', 'labView', 'planButton', 'showSiteCoverage',
                 'plannerCoverageCompare', 'siteAssessmentMessage',
                 'compareRepeaterList', 'compareNearest', 'compareClear',
                 'compareScope', 'compareShowExisting', 'compareShowProposed',
                 'compareShowOverlap', 'compareShowUnknown', 'compareShowWardrive',
                 'compareExistingArea', 'compareProposedArea',
                 'compareOverlapArea', 'compareAdditionalArea'):
        assert item in ids.ids, item


def test_api_payload_and_limits():
    html = combined_source()
    assert 'active_repeater_ids:null' in html  # unchanged C3 ranking
    assert 'payload.active_repeater_ids=[...compareSelected].sort()' in html
    assert 'payload.existing_antenna_height_m=UK_RADIO.existing_height_m' in html
    assert 'payload.existing_radio_profiles=Object.fromEntries(' in html
    assert 'MAX_COMPARE_SELECTED=8' in html
    assert 'compareSelected.size>=MAX_COMPARE_SELECTED' in html
    assert 'if(version!==inspectionId)return;' in html
    assert 'result.status' in html
    assert 'definite_modelled_additional_local_area_m2' in html
    assert "fetch('/api/lab/coverage-assessment'" in html
    assert "fetch('/api/lab/plan/c3'" in html
    assert 'source API may be capped' in html or 'source may be capped' in html


def test_jinja_and_javascript_syntax():
    from jinja2 import Environment
    html = combined_source()
    Environment().parse(html)
    if not shutil.which('node'):
        import pytest
        pytest.skip('Node.js unavailable')
    for script in re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>', html, re.S):
        result = subprocess.run(['node', '--check', '--input-type=commonjs'],
                                input=script, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr


def test_comparison_classification_executable():
    if not shutil.which('node'):
        import pytest
        pytest.skip('Node.js unavailable')
    html = combined_source()
    start = html.index('  function compareClassify(cell){')
    end = html.index('\n  function updateCompareVisibility()', start)
    js = html[start:end]
    harness = r'''
const check=(e,p,kind,unresolved=false)=>{
 const r=compareClassify({existing_state:e,proposed_local_state:p});
 if(r.kind!==kind||Boolean(r.unresolved)!==unresolved)
   throw Error(`${e}/${p}: got ${r.kind} unresolved=${r.unresolved}`);
};
check('pass','pass','overlap');
check('fail','pass','proposed');
check('pass','fail','existing');
check('unknown','pass','proposed',true);
check('unassessed','pass','proposed',true);
check('fail','fail','none');
check('unknown','unknown','unknown',true);
'''
    result = subprocess.run(['node', '-e', js + '\n' + harness],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
