"""Current C3-R1 public UI contracts.

These replace retired Stage B / early Stage C *presentation* contracts only.
Backend tests remain unchanged. Static checks are complemented by Playwright tests.
"""

from frontend_contract_source import combined_source
from html.parser import HTMLParser
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parent
TEMPLATE = ROOT / 'templates' / 'index.html'


def source():
    return combined_source()


class _IDs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'id' in attrs:
            self.ids.append(attrs['id'])


# Each migrated assertion checks the current behaviour or a current safety
# property. Absence requirements guard against accidentally restoring retired UI.
CONTRACTS = {
 'single_planner': (
     ('id="mapTab"', 'id="labTab"', 'id="planButton"',
      "fetch('/api/lab/plan/c3'", 'id="c3PlannerSites"'),
     ("fetch('/api/lab/stage-b/explore'", "fetch('/api/lab/plan'", 'id="stageBPairRun"')),
 'ranking': (
     ('report.recommendations', 'site.rank', 'weighted_marginal_area_m2_equivalent',
      'marginal_modelled_local_area_m2', 'siteMarkers.set(Number(site.rank),pin)'), ()),
 'weighting': (
     ('weighted_marginal_area_m2_equivalent', 'evidence-weighted modelled coverage',
      'report.observation_sampling?.sampled', 'stale survey cells excluded'), ()),
 'uncertainty': (
     ('Partial wardriving sample; unsampled areas are unknown.',
      'none verified.', 'Predictions are not confirmed reception or connectivity.',
      'incomplete, ', 'skipped options'), ()),
 'local_coverage': (
     ("fetch('/api/lab/coverage-assessment'", 'cell_size_m:1000',
      "cell.proposed_local_state!=='pass'||!cell.geometry", 'L.geoJSON(',
      'local 1 km RF pass cells displayed'), ()),
 'backhaul': (
     ("fetch('/api/lab/c3/backhaul'", 'screened_path_count',
      'repeater_evidence_tier', 'theoretical screened paths', 'unverified'), ()),
 'paths': (
     ('function pathKind(', 'function drawBackhaulPaths()',
      'connectionPathsLayer.clearLayers()', 'L.polyline([[site.lat,site.lon],[p.lat,p.lon]]',
      "kind==='clear'?'#00E599'", "kind==='blocked'?'#EF4444'",
      "kind==='unknown'?'5 5'"), ()),
 'overlay': (
     ('const areaLayer=L.layerGroup().addTo(labMap)',
      'pins=L.layerGroup().addTo(labMap)', 'coverage=L.layerGroup().addTo(labMap)',
      'connectionPathsLayer=L.layerGroup().addTo(labMap)',
      'pins.clearLayers();coverage.clearLayers();connectionPathsLayer.clearLayers()'), ()),
 'clear': (
     ("$('clearArea').onclick=()=>", 'areaLayer.clearLayers();clearResults()',
      "$('planButton').disabled=true", '++inspectionId', '++runId'), ()),
 'stale': (
     ('if(current!==runId)return;', 'if(version!==inspectionId)return;',
      'if(!response.ok)throw Error', 'Planning unavailable:',
      'RF inspection unavailable:', 'Backhaul assessment unavailable:'), ()),
 'failure': (
     ('No complete RF site-height assessments; no locations can be ranked.',
      'no site produced positive additional modelled coverage.',
      'assessment_summary', 'summary.incomplete', 'summary.skipped'), ()),
 'site_coords': (
     ('[site.lat,site.lon],site.height_m',
      'site:{id:site.site_id||String(site.rank),lat:site.lat,lon:site.lon,height_m:site.height_m}',
      'function inspectionBounds(site)', 'selectedSite=site'), ()),
 'selection': (
     ('pin.on(\'click\',()=>selectSite(site))',
      'row.onclick=()=>{pin.openPopup();selectSite(site)}',
      'siteMarkers.set(Number(site.rank),pin)',
      "setAttribute('aria-pressed'"), ()),
 'manual_bounds': (
     ('id="areaSouth"', 'id="areaWest"', 'id="areaNorth"',
      'id="areaEast"', 'id="applyBounds"', 'function setBounds(',
      'Invalid planning bounds'), ()),
 'settings': (
     ('id="candidateGain"', '3 dBi omni', '6 dBi omni',
      'id="maxCandidateHeight"', 'value="3"', 'value="5"',
      'value="8"', 'value="10"', 'value="12"'), ()),
 'radio': (
     ('frequency_mhz:869.618', 'tx_dbm:22', 'loss_db:0.5',
      'receiver_sensitivity_dbm', 'fresnel_clearance_fraction:0.6',
      'not a claim that your transmitter produces 22 dBm'), ()),
 'layers': (
     ('id="plannerLayers"', 'id="showExistingRepeaters"',
      'id="showConnectionPaths"', 'id="showAllConnectionPaths"',
      'id="showSiteCoverage"', 'id="mapLegend"'), ()),
 'legend': (
     ('<details id="mapLegend" aria-label="Map key">',
      '<summary>Map key</summary>', 'New coverage', 'Improved reception',
      'Existing coverage', 'Unresolved coverage',
      'Little or no improvement',
      'Dashed border: uncertain prediction',
      'Likely connection', 'Unlikely connection', 'Uncertain connection',
      'Predictions are not confirmed reception or connectivity.'), ()),
 'legend_colors': (
     ('--signal: #00E599;', '--blocked: #EF4444;', '--unassessed: #64748B;',
      '#mapLegend .mk-coverage { background: rgba(0,229,153,.35);',
      '#mapLegend .mk-pass::before',
      '#mapLegend .mk-fail::before { border-color: var(--blocked); }',
      '#mapLegend .mk-unknown::before { border-color: var(--unassessed); border-top-style: dashed; }',
      "kind==='clear'?'#00E599'", "kind==='blocked'?'#EF4444'"), ()),
 'reception': (
     ('id="mapView"', 'id="search"', 'id="session"',
      "fetch('/api/coverage?'", 'renderSelected();',
      'id="overlap"', 'id="summary"'), ()),
 'mobile': (
     ('@media (max-width: 900px)', '@media (max-width: 520px)',
      '@media (min-width: 600px) and (max-width: 900px) and (orientation: landscape)',
      '#plannerMapPanel', '#plannerToolbar',
      'grid-template-rows: minmax(0, 55fr) minmax(0, 45fr)',
      'overflow-y: auto', 'height: 100dvh'), ()),
 'no_auto': (
     ("$('planButton').onclick=async()=>", 'if(!bounds||running)return;',
      "$('planButton').disabled=true", 'if(!bounds||running)return;'), ()),
 'directory': (
     ("fetch('/api/lab/coverage-assessment/repeaters'",
      'const DIRECTORY_MIN_ZOOM=12',
      'drawExistingRepeaters()'), ('activity unverified', 'activity is unverified')),
 'no_legacy': (
     ("fetch('/api/lab/plan/c3'", 'id="c3PlannerResults"'),
     ('id="stageBPairPanel"', 'id="stageCUnifiedResults"',
      'id="stageBExploreResults"', 'id="coverageSettingsPanel"',
      'id="stageCManualExplore"')),
 'terrain': (
     ('terrain_status', 'fresnel_status', 'minimum_margin_db',
      'terrain_blocked', 'insufficient_fresnel_clearance'), ()),
 'no_unverified_pass': (
     ("if(rf.status!=='calculated')return 'unknown'",
      "if(!c||c.minimum_margin_db==null)return 'unknown'",
      "return c.screened_plausible?'clear':'blocked'"), ()),
}


def assert_contract(name):
    html = source()
    required, absent = CONTRACTS[name]
    for token in required:
        assert token in html, f'{name}: missing current-C3 safeguard {token!r}'
    for token in absent:
        assert token not in html, f'{name}: retired UI unexpectedly present {token!r}'


def assert_document_structure():
    from jinja2 import Environment
    html = source()
    Environment().parse(html)
    parser = _IDs()
    parser.feed(html)
    assert len(parser.ids) == len(set(parser.ids)), 'Duplicate HTML IDs'
    for element_id in ('mapView', 'labView', 'plannerMapPanel',
                       'plannerSidebar', 'c3SimpleSettings', 'c3PlannerResults'):
        assert element_id in parser.ids
    assert parser.ids.index('plannerMapPanel') < parser.ids.index('plannerSidebar')


def assert_path_kind_behaviour():
    """Execute current JS classification, not just a source-string check."""
    if not shutil.which('node'):
        import pytest
        pytest.skip('Node.js unavailable')
    html = source()
    start = html.index(' function pathKind(')
    end = html.index('\n // Draw the nearest five assessed paths', start)
    js = html[start:end]
    harness = r'''
const choice={paths:[{public_key:'r',terrain_status:'terrain_clear',minimum_margin_db:3,screened_plausible:true}]};
const clear={public_key:'r',terrain_status:'terrain_clear',fresnel_status:'sufficient_fresnel_clearance',rf_diagnostics:{status:'calculated'}};
if(pathKind(clear,choice)!=='clear')throw Error('valid theoretical path lost');
if(pathKind({...clear,terrain_status:'terrain_blocked'},choice)!=='blocked')throw Error('blocked terrain shown as clear');
if(pathKind({...clear,fresnel_status:'unassessed'},choice)!=='unknown')throw Error('unassessed Fresnel claimed clear');
if(pathKind({...clear,rf_diagnostics:{status:'unavailable'}},choice)!=='unknown')throw Error('unavailable RF claimed clear');
if(pathKind(clear,null)!=='unknown')throw Error('missing RF option claimed clear');
const fail={paths:[{public_key:'r',terrain_status:'terrain_clear',minimum_margin_db:-4,screened_plausible:false}]};
if(pathKind(clear,fail)!=='blocked')throw Error('negative margin claimed clear');
'''
    result = subprocess.run(['node', '-e', js+'\n'+harness],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def assert_overlay_draw_behaviour():
    """Exercise current Leaflet path rendering with a stubbed map and layers."""
    if not shutil.which('node'):
        import pytest
        pytest.skip('Node.js unavailable')
    html = source()
    start = html.index(' function drawBackhaulPaths(){')
    end = html.index('\n async function inspectBackhaul(', start)
    js = html[start:end]
    harness = r'''
const drawn=[];
let clears=0;
const connectionPathsLayer={clearLayers(){clears++;drawn.length=0},addTo(){}};
const labMap={removeLayer(){this.removed=true}};
const L={polyline:(points,style)=>({addTo(layer){if(layer!==connectionPathsLayer)throw Error('wrong layer');drawn.push({points,style});}})};
const nodes={showAllConnectionPaths:{checked:false},showConnectionPaths:{checked:true},siteBackhaulMessage:{dataset:{baseStatus:'screened'},textContent:''}};
const $=id=>nodes[id];
const pathKind=p=>p.kind;
const distanceKm=()=>0;
const site={lat:51.5,lon:-1.7};
const paths=Array.from({length:7},(_,i)=>({lat:51.51+i*.01,lon:-1.7,distance_km:7-i,public_key:'k'+i,kind:i===0?'unknown':i===1?'blocked':'clear'}));
let lastBackhaul={site,choice:{},paths};
drawBackhaulPaths();
if(drawn.length!==5)throw Error('default did not limit to nearest five');
if(drawn[0].points[0][0]!==site.lat||drawn[0].points[0][1]!==site.lon)throw Error('path origin incorrect');
if(!nodes.siteBackhaulMessage.textContent.includes('5 of 7'))throw Error('path count incorrect');
nodes.showAllConnectionPaths.checked=true;
drawBackhaulPaths();
if(drawn.length!==7)throw Error('show all did not draw all');
if(!drawn.some(x=>x.style.color==='#64748B'&&x.style.dashArray==='5 5'&&x.style.interactive===false))throw Error('unknown path must be grey, dashed and non-interactive');
if(!drawn.some(x=>x.style.color==='#EF4444'&&x.style.interactive===false))throw Error('blocked path colour or interaction incorrect');
if(!drawn.some(x=>x.style.color==='#00E599'&&x.style.interactive===false))throw Error('clear path colour or interaction incorrect');
nodes.showConnectionPaths.checked=false;
drawBackhaulPaths();
if(!labMap.removed)throw Error('hidden paths layer still on map');
lastBackhaul=null;
drawBackhaulPaths();
if(drawn.length!==0)throw Error('old paths not cleared');
if(clears<4)throw Error('clear not invoked');
'''
    result = subprocess.run(['node', '-e', js+'\n'+harness],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
