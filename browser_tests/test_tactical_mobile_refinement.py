"""Run against the local Tactical Workbench with pytest-playwright.

Example:
  C3P_BASE_URL=http://127.0.0.1:8101 python3 -m pytest -q \
    browser_tests/test_tactical_mobile_refinement.py --tb=short
"""
import os

import pytest

BASE = os.environ.get("C3P_BASE_URL", "http://127.0.0.1:8101")


@pytest.mark.parametrize("width,height", [(320, 640), (375, 812), (390, 844)])
def test_phone_portrait_reception_controls_do_not_clip(page, width, height):
    page.set_viewport_size({"width": width, "height": height})
    page.goto(BASE, wait_until="domcontentloaded")
    page.locator("#mapView").wait_for(state="visible")
    measurements = page.evaluate("""() => {
      const rect = selector => {
        const el = document.querySelector(selector), r = el.getBoundingClientRect();
        return {x:r.x, y:r.y, width:r.width, height:r.height};
      };
      return {
        header: rect('.command-bar'), map: rect('.reception-canvas'),
        inspector: rect('.reception-inspector'),
        buttons: [...document.querySelectorAll('.reception-layer-toolbar button[data-layer]')].map(el => {
          const r = el.getBoundingClientRect();
          return {width:r.width, height:r.height, clipped:el.scrollWidth > el.clientWidth + 1};
        }),
        inspectorOverflow: getComputedStyle(document.querySelector('.reception-inspector')).overflowY,
        bodyOverflow: getComputedStyle(document.body).overflowY,
        documentWidth: document.documentElement.scrollWidth,
      };
    }""")
    assert abs(measurements["header"]["height"] - 48) <= 2
    assert measurements["map"]["height"] >= (height - 48) * .53
    assert measurements["inspector"]["y"] >= measurements["map"]["y"] + measurements["map"]["height"] - 2
    assert measurements["inspectorOverflow"] == "auto"
    assert measurements["bodyOverflow"] == "hidden"
    assert measurements["documentWidth"] <= width + 2
    assert len(measurements["buttons"]) == 3
    assert all(b["width"] >= 65 and b["height"] >= 36 and not b["clipped"] for b in measurements["buttons"])
    for text in ("Heatmap", "Dots", "Both"):
        assert page.get_by_role("button", name=text, exact=True).is_visible()


@pytest.mark.parametrize("width,height", [(320, 640), (375, 812), (667, 375)])
def test_planner_stays_in_viewport_on_phones(page, width, height):
    page.set_viewport_size({"width": width, "height": height})
    page.goto(BASE, wait_until="domcontentloaded")
    page.locator("#labTab").click()
    page.locator("#labView").wait_for(state="visible")
    boxes = page.evaluate("""() => {
      const get = s => {const r = document.querySelector(s).getBoundingClientRect();
        return {x:r.x, y:r.y, width:r.width, height:r.height, right:r.right};};
      return {map:get('#plannerMapPanel'), inspector:get('#plannerSidebar'),
        documentWidth:document.documentElement.scrollWidth};
    }""")
    assert boxes["documentWidth"] <= width + 2
    if width == 667:
        assert boxes["map"]["height"] >= height - 60
        assert boxes["inspector"]["x"] >= boxes["map"]["right"] - 2
    else:
        assert boxes["map"]["height"] >= (height - 48) * .53
        assert boxes["inspector"]["y"] >= boxes["map"]["y"] + boxes["map"]["height"] - 2


def test_desktop_inspector_is_400px_and_map_fills_remaining_width(page):
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(BASE, wait_until="domcontentloaded")
    page.locator("#labTab").click()
    values = page.evaluate("""() => {
      const a=document.querySelector('#plannerMapPanel').getBoundingClientRect();
      const b=document.querySelector('#plannerSidebar').getBoundingClientRect();
      return {mapWidth:a.width, inspectorWidth:b.width, mapHeight:a.height};
    }""")
    assert abs(values["inspectorWidth"] - 400) <= 2
    assert values["mapWidth"] >= 1035
    assert values["mapHeight"] >= 840
