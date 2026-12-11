"""Browser-level Stage C map checks, using deterministic inspection responses.

Requires running local Flask and pytest-playwright Chromium. Does not modify
production HTML: test-only hooks are injected into the served response.
"""
import os
from playwright.sync_api import Page, expect

BASE = os.environ.get('MESHCORE_TEST_URL', 'http://127.0.0.1:8080').rstrip('/')
HOOK = r'''
 window.__c2test = {
  prepare: (rank, lat, lon) => {
   activeResult = {planning_area:{south:51.50,west:-1.85,north:51.65,east:-1.65},
    settings:{existing_repeater_height_m:8,max_radius_km:15}};
   stageBLastAssessment = {boundary:activeResult.planning_area,cell_size_m:1000,
    proposed_repeater:{coordinates:[lat,lon],antenna_height_m:8}};
   stageCUnifiedActive=true;
   stageCFinalSites.set(rank,{id:'fixture-'+rank,lat,lon,local_pass_area_m2:1000000,
    distinct_from_higher_ranked_area_m2:1000000,shared_with_higher_ranked_area_m2:0,
    weighted_local_pass_area_m2:1000000,backhaul_state:'unknown'});
  },
  inspect: (rank) => stageCInspectRecommendation(rank),
  state: () => ({
   coverage:stageCInspectionLayer.getLayers().length,
   paths:stageCConnectionLayer.getLayers().length,
   selected:stageCSelectedConnectionLayer.getLayers().length,
   lines:stageCConnectionLayer.getLayers().map(l=>({
    color:l.options.color, coords:l.getLatLngs().map(p=>[p.lat,p.lng])
   })),
   coveragePaneVisible:labMap.hasLayer(stageCInspectionLayer),
   pathPaneVisible:labMap.hasLayer(stageCConnectionLayer)
  })
 };
'''


def _setup(page: Page):
    errors = []
    page.on('pageerror', lambda exc: errors.append(str(exc)))

    def home(route):
        response = route.fetch()
        html = response.text()
        marker = '})();\n</script>\n<script>\n// Map shortcuts'
        assert html.count(marker) == 1, 'Planner script boundary changed; update fixture hook'
        html = html.replace(marker, HOOK + '\n})();\n</script>\n<script>\n// Map shortcuts', 1)
        route.fulfill(response=response, body=html, content_type='text/html; charset=utf-8')

    page.route('**/', home)
    page.route('**/api/lab/coverage-assessment', lambda route: route.fulfill(json={
        'status':'available','computation_limits':{'status':'not_reached'},
        'proposed_local_pass_area_m2':1000000,
        'terrain_data':{'status':'Terrain analysis performed'},
        'cell_state_counts':{'proposed_local':{'pass':1,'fail':0,'unknown':0,'unassessed':0}},
        'cells':[{'id':'fixture-cell','area_m2':1000000,'proposed_local_state':'pass',
          'geometry':{'type':'Polygon','coordinates':[[[-1.761,51.561],[-1.758,51.561],
           [-1.758,51.564],[-1.761,51.564],[-1.761,51.561]]]}}]
    }))
    page.route('**/api/lab/connections', lambda route: route.fulfill(json={
        'connection_count':2,'terrain_status':'Terrain visibility assessed',
        'counts':{'terrain_clear':1,'terrain_blocked':1,'unassessed':0,'terrain_unavailable':0},
        'interpretation':'Terrain screening only',
        'connections':[
          {'name':'Clear fixture','lat':51.57,'lon':-1.75,'distance_km':1.4,'status':'terrain_clear'},
          {'name':'Blocked fixture','lat':51.55,'lon':-1.77,'distance_km':1.7,'status':'terrain_blocked'}]
    }))
    page.goto(BASE + '/', wait_until='domcontentloaded')
    page.locator('#labTab').click()
    page.wait_for_function('window.__c2test && document.querySelector("#labMap .leaflet-pane")')
    return errors


def test_coverage_and_green_red_paths_coexist(page: Page):
    errors = _setup(page)
    page.evaluate('window.__c2test.prepare(1,51.562,-1.759)')
    page.evaluate('window.__c2test.inspect(1)')
    expect(page.locator('#stageCSelectedSite')).to_contain_text('Nearby repeater paths')
    state = page.evaluate('window.__c2test.state()')
    assert state['coverage'] == 1, state
    assert state['paths'] == 2, state
    assert {line['color'] for line in state['lines']} == {'#47d18c','#ff8580'}
    assert state['coveragePaneVisible'] and state['pathPaneVisible']
    assert not errors, errors


def test_switching_site_replaces_old_geometry(page: Page):
    errors = _setup(page)
    page.evaluate('window.__c2test.prepare(1,51.562,-1.759)')
    page.evaluate('window.__c2test.inspect(1)')
    page.evaluate('window.__c2test.prepare(2,51.585,-1.805)')
    page.evaluate('window.__c2test.inspect(2)')
    expect(page.locator('#stageCSelectedSite h3')).to_contain_text('Recommended #2')
    state = page.evaluate('window.__c2test.state()')
    assert state['coverage'] == 1 and state['paths'] == 2, state
    assert all(line['coords'][0] == [51.585,-1.805] for line in state['lines']), state
    assert state['selected'] == 0
    assert not errors, errors
