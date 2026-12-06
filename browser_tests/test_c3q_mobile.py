"""Real-browser mobile viewport checks for C3-Q (no RF calculation needed)."""
import os
import pytest
from playwright.sync_api import sync_playwright, expect

BASE_URL = os.environ.get('C3P_BASE_URL', 'http://127.0.0.1:8081')


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        yield browser
        browser.close()


def open_mobile(browser, width, height):
    context = browser.new_context(
        viewport={'width': width, 'height': height},
        is_mobile=True,
        has_touch=True,
        device_scale_factor=2,
    )
    page = context.new_page()
    response = page.goto(BASE_URL, wait_until='domcontentloaded')
    assert response is not None and response.status == 200
    return context, page


def no_horizontal_overflow(page, tolerance=2):
    values = page.evaluate('''() => ({
      document: document.documentElement.scrollWidth,
      viewport: document.documentElement.clientWidth,
      body: document.body.scrollWidth
    })''')
    assert values['document'] <= values['viewport'] + tolerance, values
    assert values['body'] <= values['viewport'] + tolerance, values


def rect(page, selector):
    return page.locator(selector).bounding_box()


@pytest.mark.parametrize('width,height', [(320, 640), (375, 812), (390, 844), (667, 375)])
def test_mobile_planner_fits_and_controls_are_docked(browser, width, height):
    context, page = open_mobile(browser, width, height)
    try:
        page.locator('#labTab').click()
        expect(page.locator('#labView')).to_be_visible()
        expect(page.locator('#labMap')).to_be_visible()
        no_horizontal_overflow(page)
        panel = rect(page, '#plannerMapPanel')
        map_box = rect(page, '#labMap')
        toolbar = rect(page, '#plannerToolbar')
        status = rect(page, '#plannerStatus')
        assert panel and map_box and toolbar and status
        inspector = rect(page, '#plannerSidebar')
        assert inspector
        assert map_box['width'] <= width + 2
        assert map_box['height'] > 0
        assert toolbar['x'] >= map_box['x'] - 2
        assert toolbar['x'] + toolbar['width'] <= map_box['x'] + map_box['width'] + 2
        assert toolbar['y'] >= map_box['y'] - 2
        assert toolbar['y'] + toolbar['height'] <= map_box['y'] + map_box['height'] + 2
        assert status['y'] >= map_box['y'] - 2
        assert status['y'] + status['height'] <= map_box['y'] + map_box['height'] + 2
        if width >= 600 and width > height:
            # Landscape: side-by-side, so the map retains usable height.
            assert map_box['height'] >= height - 60
            assert inspector['x'] >= map_box['x'] + map_box['width'] - 2
        else:
            # Portrait: map uses 55% of the viewport below the command bar.
            assert map_box['height'] >= (height - 48) * 0.53
            assert inspector['y'] >= map_box['y'] + map_box['height'] - 2
        expect(page.locator('#candidateGain')).to_be_visible()
        expect(page.locator('#maxCandidateHeight')).to_be_visible()
    finally:
        context.close()


def test_mobile_area_selection_and_clear(browser):
    context, page = open_mobile(browser, 375, 812)
    try:
        page.locator('#labTab').click()
        page.locator('details:has(#areaSouth) > summary').click()
        for field, value in {
            'areaSouth': '51.52', 'areaWest': '-1.83',
            'areaNorth': '51.61', 'areaEast': '-1.67',
        }.items():
            page.locator('#' + field).fill(value)
        page.locator('#applyBounds').click()
        expect(page.locator('#planButton')).to_be_enabled()
        page.locator('#clearArea').click()
        expect(page.locator('#planButton')).to_be_disabled()
        no_horizontal_overflow(page)
    finally:
        context.close()


def test_mobile_layer_and_legend_controls(browser):
    context, page = open_mobile(browser, 390, 844)
    try:
        page.locator('#labTab').click()
        layers = page.locator('#plannerLayers')
        layers.locator('summary').click()
        expect(layers).to_have_attribute('open', '')
        expect(page.locator('#showAllConnectionPaths')).to_be_visible()
        layers.locator('summary').click()
        legend = page.locator('#mapLegend')
        legend.locator('summary').click()
        expect(legend).to_have_attribute('open', '')
        no_horizontal_overflow(page)
    finally:
        context.close()


def test_reception_map_fits_mobile(browser):
    context, page = open_mobile(browser, 375, 812)
    try:
        expect(page.locator('#mapView')).to_be_visible()
        expect(page.locator('#map')).to_be_visible()
        no_horizontal_overflow(page)
        expect(page.locator('#search')).to_be_visible()
    finally:
        context.close()
