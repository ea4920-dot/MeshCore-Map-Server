import os
import pytest
from playwright.sync_api import sync_playwright, expect

BASE_URL = os.environ.get(
    "C3P_BASE_URL", "http://127.0.0.1:8081"
)

@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        yield browser
        browser.close()

@pytest.fixture
def page(browser):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    yield page
    page.close()

def open_planner(page):
    response = page.goto(BASE_URL, wait_until="domcontentloaded")
    assert response.status == 200
    page.locator("#labTab").click()
    expect(page.locator("#labView")).to_be_visible()

def select_area(page):
    page.locator("details:has(#areaSouth) > summary").click()
    for field, value in {
        "areaSouth": "51.52",
        "areaWest": "-1.83",
        "areaNorth": "51.61",
        "areaEast": "-1.67",
    }.items():
        page.locator("#" + field).fill(value)
    page.locator("#applyBounds").click()
    expect(page.locator("#planButton")).to_be_enabled()

def run_planner(page):
    open_planner(page)
    select_area(page)
    page.locator("#planButton").click()
    expect(page.locator("#plannerStatus")).to_contain_text(
        "ranked recommendations ready", timeout=120000
    )
    rows = page.locator("#c3PlannerSites .c3-site")
    expect(rows.first).to_be_visible()
    return rows

def test_planner_loads(page):
    open_planner(page)
    expect(page.locator("#labMap")).to_be_visible()
    expect(page.locator("#planButton")).to_be_visible()

def test_simplified_settings(page):
    open_planner(page)
    assert page.locator("#candidateGain option").all_text_contents() == [
        "3 dBi omni", "6 dBi omni"
    ]

def test_ranked_recommendations(page):
    rows = run_planner(page)
    assert 1 <= rows.count() <= 5
    assert rows.first.get_attribute("data-rank") == "1"
    assert page.locator(".c3-ranked-pin").count() == rows.count()

def test_coverage_and_backhaul(page):
    rows = run_planner(page)
    rows.first.click()
    expect(page.locator("#siteAssessmentMessage")).to_contain_text(
        "RF pass cells displayed", timeout=45000
    )
    expect(page.locator("#siteBackhaulMessage")).to_contain_text(
        "paths assessed or attempted", timeout=45000
    )

def test_clear_area(page):
    run_planner(page)
    page.locator("#clearArea").click()
    expect(page.locator("#planButton")).to_be_disabled()
    assert page.locator("#c3PlannerSites .c3-site").count() == 0
    assert page.locator(".c3-ranked-pin").count() == 0
