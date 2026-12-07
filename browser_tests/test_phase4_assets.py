"""Phase 4 live browser smoke checks for the external frontend assets."""
import os
from playwright.sync_api import expect

BASE_URL = os.environ.get('C3P_BASE_URL', 'http://127.0.0.1:8080')


def test_external_scripts_and_planner_workbench(page):
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    response = page.goto(BASE_URL, wait_until='domcontentloaded')
    assert response.status == 200
    page.wait_for_function('Boolean(window.meshcorePlannerMap)')
    expect(page.locator('#mapView')).to_be_visible()
    page.locator('#labTab').click()
    expect(page.locator('#labView')).to_be_visible()
    expect(page.locator('#plannerMapPanel')).to_be_visible()
    page.locator('#inspectorTabCoverage').click()
    expect(page.locator('#plannerCoverageCompare')).to_be_visible()
    assert not errors, errors


def test_mobile_workbench_stays_inside_viewport(page):
    page.set_viewport_size({'width':390, 'height':844})
    page.goto(BASE_URL, wait_until='domcontentloaded')
    page.locator('#labTab').click()
    page.wait_for_function('Boolean(window.meshcorePlannerMap)')
    values = page.evaluate("""() => ({
      documentWidth: document.documentElement.scrollWidth,
      viewportWidth: window.innerWidth,
      mapHeight: document.getElementById('plannerMapPanel').getBoundingClientRect().height,
      inspectorHeight: document.getElementById('plannerSidebar').getBoundingClientRect().height,
      viewportHeight: window.innerHeight
    })""")
    assert values['documentWidth'] <= values['viewportWidth'] + 1
    assert values['mapHeight'] >= (values['viewportHeight'] - 48) * .53
    assert values['inspectorHeight'] > 100
