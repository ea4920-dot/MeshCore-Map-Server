
import os

from playwright.sync_api import Page

BASE_URL = os.getenv(
    "MESHCORE_TEST_URL",
    "http://127.0.0.1:8080",
)


def test_planner_loads(page: Page):
    errors = []

    page.on("pageerror", lambda error: errors.append(str(error)))

    response = page.goto(BASE_URL, wait_until="domcontentloaded")

    assert response is not None
    assert response.status == 200

    page.locator("#labTab").click()

    assert page.locator("#labView").is_visible()
    assert page.locator("#labMap").is_visible()

    assert page.locator("#quickPlanButton").count() == 1

    assert errors == [], f"JavaScript errors: {errors}"
