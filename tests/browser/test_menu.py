"""The phone menu: Explore, Replay, Accuracy and More stay visible; the rest sits
under More, which closes on a pick, a tap outside and Escape. Wide screens keep
every link in the bar and no More button."""

from __future__ import annotations

import pytest

from .conftest import finding, goto, page_checks, settle, shot, wait_js

PHONE_SIZES = ["320x640", "360x800", "390x844", "412x915"]
BAR = r"""() => [...document.querySelectorAll('.top nav > a, .top nav .more-btn')]
  .filter(e => e.offsetParent !== null).map(e => {
    const r = e.getBoundingClientRect();
    return [e.innerText.replace(/\s+/g, ' ').trim(), Math.round(r.left), Math.round(r.right)]; })"""
MENU_OPEN = "() => !document.getElementById('more-menu').hidden"
MENU_SHUT = "() => document.getElementById('more-menu').hidden"


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("vp", PHONE_SIZES)
def test_phone_menu(open_page, vp, theme):
    page, probe = open_page("chromium", vp, theme, touch=True)
    where = f"menu {vp} {theme}"
    goto(page, "/#/explore")
    settle(page)
    width = page.evaluate("window.innerWidth")
    bar = page.evaluate(BAR)
    assert [b[0] for b in bar] == ["Explore", "Replay", "Accuracy", "More ▾"], bar
    for label, left, right in bar:
        if left < 0 or right > width:
            finding("high", where, f"'{label}' is cut off ({left}-{right} of {width} px)")
    assert not page_checks(page, where)
    more = page.locator("#more-btn")
    more.tap()
    wait_js(page, MENU_OPEN)
    assert more.get_attribute("aria-expanded") == "true"
    box = page.locator("#more-menu").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= width, box
    assert [t.strip() for t in page.locator("#more-menu a").all_inner_texts()] == [
        "Guided tour", "Integrations", "API", "GitHub"]
    shot(page, f"menu-{vp}-{theme}")
    page.keyboard.press("Escape")
    wait_js(page, MENU_SHUT)
    assert page.evaluate("document.activeElement.id") == "more-btn"
    assert page.url.endswith("#/explore")  # Escape closed the menu and did nothing else
    more.tap()
    wait_js(page, MENU_OPEN)
    page.touchscreen.tap(width // 2, page.evaluate("window.innerHeight") - 20)  # outside
    wait_js(page, MENU_SHUT)
    more.tap()
    page.locator("#more-menu a", has_text="API").tap()
    wait_js(page, "() => location.hash === '#/api'")
    wait_js(page, MENU_SHUT)
    assert "on" in more.get_attribute("class")  # the open page is inside More
    goto(page, "/#/accuracy")
    settle(page)
    assert "on" not in (more.get_attribute("class") or "")
    more.tap()
    page.locator("#more-menu a", has_text="Guided tour").tap()
    wait_js(page, "() => location.hash.startsWith('#/tour') && document.querySelector('.tour')")
    assert "on" in more.get_attribute("class")
    assert not probe.flush(where)


def test_tour_button_on_the_phone_home_page(open_page):
    page, probe = open_page("chromium", "360x800", "dark", touch=True)
    goto(page, "/")
    settle(page)
    btn = page.get_by_role("link", name="▶ Take a 75-second tour")
    box = btn.bounding_box()
    assert box and box["y"] + box["height"] <= 800, box  # visible without scrolling
    assert not probe.flush("home tour button")


@pytest.mark.parametrize("vp", ["768x1024", "1366x768"])
def test_wide_screens_keep_every_link(open_page, vp):
    page, probe = open_page("chromium", vp, "light")
    goto(page, "/#/explore")
    settle(page)
    bar = [b[0] for b in page.evaluate(BAR)]
    assert bar == ["Explore", "Real incident", "Accuracy", "Integrations", "API", "GitHub"], bar
    assert not probe.flush(f"menu {vp}")
