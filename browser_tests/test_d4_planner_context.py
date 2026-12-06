"""D4 browser contract: annotations are visible and do not replace ranked sites."""
import os

import pytest
from playwright.sync_api import sync_playwright, expect

BASE_URL = os.environ.get("C3P_BASE_URL", "http://127.0.0.1:8098")


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        instance = p.chromium.launch(headless=True)
        yield instance
        instance.close()


def test_planner_displays_context_without_rf_verification(browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        page.route("**/api/lab/coverage-assessment/repeaters", lambda route:
                   route.fulfill(status=200, json={"repeaters": []}))
        page.route("**/api/lab/plan/c3", lambda route:
                   route.fulfill(status=200, json={
                       "recommendations": [{
                           "rank": 1, "site_id": "test", "lat": 51.56, "lon": -1.75,
                           "height_m": 12, "marginal_modelled_local_area_m2": 1000000,
                           "weighted_marginal_area_m2_equivalent": 1000000,
                           "reception_context": {
                               "evidence_quality": "repeated_recent_reception",
                               "recent_packet_count": 5,
                               "recent_distinct_d1_surveys": 2,
                               "candidate_rf_verified": False,
                           },
                       }],
                       "assessment_summary": {"assessed_complete_options": 1,
                                              "incomplete": [], "skipped": []},
                       "observation_sampling": {"sampled": False},
                       "current_evidence": {},
                       "screening_cell_size_m": 1000,
                       "reception_context_summary": {"status": "partial_sample", "sampled": True},
                   }))
        response = page.goto(BASE_URL, wait_until="domcontentloaded")
        assert response.status == 200
        page.locator("#labTab").click()
        page.locator("details:has(#areaSouth) > summary").click()
        for key, value in {
            "areaSouth": "51.52", "areaWest": "-1.83",
            "areaNorth": "51.61", "areaEast": "-1.67",
        }.items():
            page.locator("#" + key).fill(value)
        page.locator("#applyBounds").click()
        page.locator("#planButton").click()
        row = page.locator("#c3PlannerSites .c3-site").first
        expect(row).to_contain_text("repeated recent nearby receiver receptions")
        expect(row).to_contain_text("NOT proposed-site RF proof")
        expect(page.locator("#c3PlannerMessage")).to_contain_text(
            "D4 nearby evidence is sampled and incomplete")
        assert row.get_attribute("data-rank") == "1"
    finally:
        page.close()
