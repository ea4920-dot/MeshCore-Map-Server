"""D2-dev.3 browser checks with synthetic responses, never production data."""
import os
import pytest
from playwright.sync_api import sync_playwright, expect

BASE_URL = os.environ.get('C3P_BASE_URL', 'http://127.0.0.1:8092')
KEY = 'ab12' + '0' * 60


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        yield b
        b.close()


def test_map_confirmation_flow_is_passive_and_heard_only(browser):
    context = browser.new_context(viewport={'width': 1280, 'height': 900})
    page = context.new_page()
    requests = []
    confirmed = {'value': False}

    def route_api(route):
        path = route.request.url.split('?', 1)[0]
        if path.endswith('/api/sessions'):
            route.fulfill(json=[])
        elif path.endswith('/api/coverage'):
            route.fulfill(json={
                'shown': 1, 'capped': False, 'directory_count': 3000,
                'points': [{'lat': 51.55, 'lon': -1.77, 'rssi': -105, 'snr': 1,
                            'repeater_key': KEY, 'ts': '2026-12-05T20:00:00Z'}],
                'heard_repeaters': [{'public_key': KEY, 'name': 'Synthetic Heard Repeater',
                                     'lat': 51.55, 'lon': -1.77, 'likely_count': 1}],
            })
        elif path.endswith('/api/d2/location-candidates'):
            requests.append('scan')
            route.fulfill(json={
                'status': 'complete',
                'summary': {'eligible_repeaters': 1, 'directory_repeaters': 3000},
                'repeaters': [{'public_key': KEY, 'name': 'Synthetic Heard Repeater',
                               'published_lat': 51.55, 'published_lon': -1.77,
                               'likely_packet_count': 3,
                               'independent_d1_survey_count': 2,
                               'eligible_for_location_confirmation': True,
                               'eligibility_state': 'eligible',
                               'confirmed_location': {'lat': 51.52, 'lon': -1.71,
                                                      'height_min_m': 5, 'height_max_m': 8}
                               if confirmed['value'] else None}],
            })
        elif path.endswith('/api/d2/locations/confirm'):
            requests.append('confirm')
            assert route.request.post_data_json['public_key'] == KEY
            assert route.request.post_data_json['lat'] == 51.52
            assert route.request.headers['authorization'] == 'Bearer d2-browser-test'
            confirmed['value'] = True
            route.fulfill(json={'status': 'location_confirmed'})
        else:
            route.continue_()

    page.route('**/api/sessions', route_api)
    page.route('**/api/coverage*', route_api)
    page.route('**/api/d2/**', route_api)
    try:
        response = page.goto(BASE_URL, wait_until='domcontentloaded')
        assert response.status == 200
        expect(page.locator('#mapView')).to_be_visible()
        expect(page.locator('#d2MapPanel')).to_be_hidden()
        expect(page.locator('#labView #d2MapPanel')).to_have_count(0)
        expect(page.locator('#status')).to_contain_text('1 receptions')
        assert requests == [], 'D2 must not scan without user request'
        page.locator('#d2Open').click()
        expect(page.locator('#d2MapPanel')).to_be_visible()
        page.locator('#d2Token').fill('d2-browser-test')
        page.locator('#d2Load').click()
        expect(page.locator('#d2Message')).to_contain_text('1 eligible')
        assert requests == ['scan']
        page.evaluate('''() => {
          const markers=Object.values(repeaterLayer._layers).filter(x=>x.getPopup&&x.getPopup());
          if(markers.length!==1)throw Error('Expected one heard repeater marker');
          markers[0].fire('click');
        }''')
        page.locator('.d2-popup button').click()
        expect(page.locator('#d2Selected')).to_be_visible()
        expect(page.locator('#d2Pick')).to_be_enabled()
        page.locator('#d2Pick').click()
        expect(page.locator('#d2PickNotice')).to_be_visible()
        page.evaluate("() => map.fire('click', {latlng:L.latLng(51.52,-1.71)})")
        expect(page.locator('#d2Lat')).to_have_value('51.520000')
        expect(page.locator('#d2Lon')).to_have_value('-1.710000')
        page.locator('#d2Save').click()
        expect(page.locator('#d2Message')).to_contain_text('Location confirmed')
        assert requests == ['scan', 'confirm', 'scan']
        page.locator('#d2HeardLayer').uncheck()
        assert page.evaluate('() => Object.values(repeaterLayer._layers).filter(x=>x.getPopup&&x.getPopup()).length') == 0
    finally:
        context.close()
