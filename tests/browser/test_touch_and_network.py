"""Touch input on a phone screen and loading on a slow connection."""

from __future__ import annotations

import re

from .conftest import TIMINGS, finding, goto, settle, throttle, wait_js


def test_touch_controls(open_page, tour_cases):
    page, probe = open_page("chromium", "390x844", "dark", touch=True)
    goto(page, "/#/tour")
    wait_js(page, "() => document.querySelector('.tour-hl')")
    throttle()
    page.get_by_role("button", name=re.compile("Next")).tap()
    wait_js(page, "() => document.querySelector('.tour').innerText.includes('2 / 7')")
    page.get_by_role("button", name="✕ Exit").tap()
    wait_js(page, "() => !document.querySelector('.tour')")
    # The survival simulator takes an emission change typed into a number box.
    sim = tour_cases["simulator"]
    goto(page, f"/#/check/{sim['hotkey']}/{sim['netuid']}/simulator/{sim['block']}")
    settle(page)
    box = page.get_by_role("spinbutton")
    box.tap()
    box.fill("40")
    throttle()
    page.get_by_role("button", name="Simulate").tap()
    wait_js(page, "() => /Emission \\+40%/.test(document.querySelector('main').innerText)",
                           timeout=30000)
    assert not probe.flush("touch")


def test_slow_connection(open_page):
    """About a slow 3G line: the tour shows a loading line, never a blank page."""
    page, probe = open_page("chromium", "390x844", "dark")
    cdp = page.context.new_cdp_session(page)
    cdp.send("Network.enable")
    cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": 400,
             "downloadThroughput": 50_000, "uploadThroughput": 25_000})
    goto(page, "/#/tour")
    page.wait_for_selector(".tour", timeout=60000)
    text = page.locator(".tour").inner_text()
    if not re.search(r"Loading|1 / 7", text):
        finding("medium", "slow connection", f"tour panel shows neither loading nor step 1: {text[:80]}")
    wait_js(page, "() => document.querySelector('.tour-hl')", 90000)
    ready = page.evaluate("performance.now()") / 1000
    TIMINGS["slow connection: step 1 ready"] = f"{ready:.1f} s after page start"
    finding("info", "slow connection", f"tour step 1 ready {ready:.1f} s after page start")
    settle(page, 60000)
    assert not probe.flush("slow connection")
