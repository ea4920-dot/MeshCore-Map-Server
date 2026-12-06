"""D3-dev.4 Reception Map interaction without terrain computation."""
import os
import pytest
from playwright.sync_api import sync_playwright, expect

BASE = os.getenv('C3P_BASE_URL', 'http://127.0.0.1:8081')


def test_confidence_map_overlay_can_render_and_clear():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 390, 'height': 844})
        try:
            def reply(route):
                route.fulfill(json={
                    'cells': [{
                        'cell_id': '0,0', 'classification': 'observed_and_modelled',
                        'model_state': 'pass', 'observed_packet_count': 3,
                        'recent_packet_count': 3, 'historical_packet_count': 0,
                        'recent_distinct_d1_surveys': 2,
                        'evidence_quality': 'repeated_recent_reception',
                        'geometry': {'type': 'Polygon', 'coordinates': [[
                            [-2.505, 54.495], [-2.495, 54.495], [-2.495, 54.505],
                            [-2.505, 54.505], [-2.505, 54.495]]]},
                    }],
                    'summary': {'observation_scan': {'sampled': False}},
                    'model_status': 'available',
                })
            page.route('**/api/d3/coverage-confidence', reply)
            response = page.goto(BASE, wait_until='domcontentloaded')
            assert response.status == 200
            expect(page.locator('#d3ConfidenceControls')).to_be_visible()
            page.locator('#d3ConfidenceControls summary').click()
            page.evaluate('map.setZoom(11)')
            page.locator('#d3Assess').click()
            expect(page.locator('#d3ConfidenceMessage')).to_contain_text('1 hypothetical RF cells')
            assert page.evaluate(
                "() => d3ConfidenceLayer.getLayers().length"
            ) >= 1
            assert page.evaluate(
                "() => map.hasLayer(d3ConfidenceLayer)"
            )
            page.locator('#d3Visible').uncheck()
            expect(page.locator('#d3Visible')).not_to_be_checked()
            page.locator('#d3Clear').click()
            expect(page.locator('#d3ConfidenceMessage')).to_contain_text('cleared')
        finally:
            browser.close()
