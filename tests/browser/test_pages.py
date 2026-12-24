"""Every main page on every screen and theme: loads, no errors, no sideways scroll,
no raw null/undefined/NaN."""

from __future__ import annotations

import json
import time
import urllib.request

import pytest

from .conftest import BASE, PHONES, _api_times, cases, goto, page_checks, settle, shot


@pytest.fixture(scope="module")
def tour_cases():
    _api_times.append(time.time())
    req = urllib.request.Request(BASE + "/api/tour", headers={"User-Agent": "nd-browser-tests"})
    return json.load(urllib.request.urlopen(req, timeout=30))["cases"]


def pages(c):
    ev, vl, sim = c["evicted"], c["validator_loss"], c["simulator"]
    return [
        ("home", "/#/"),
        ("explore", "/#/explore"),
        ("diagnosis", f"/#/check/{ev['hotkey']}/{ev['netuid']}/diagnosis/{ev['block']}"),
        ("xray", f"/#/check/{vl['hotkey']}/{vl['netuid']}/xray/{vl['block']}"),
        ("simulator", f"/#/check/{sim['hotkey']}/{sim['netuid']}/simulator/{sim['block']}"),
        ("timeline", f"/#/check/{vl['hotkey']}/{vl['netuid']}/timeline"),
        ("replay", "/#/replay"),
        ("accuracy", "/#/accuracy"),
        ("api", "/#/api"),
        ("integrations", "/#/integrations"),
    ]


@pytest.mark.parametrize("browser,vp,theme", cases())
def test_pages(open_page, tour_cases, browser, vp, theme):
    page, probe = open_page(browser, vp, theme)
    bad = []
    for name, path in pages(tour_cases):
        where = f"{browser} {vp} {theme} {name}"
        goto(page, path)
        try:
            settle(page)
        except Exception as e:  # noqa: BLE001 - reported, not hidden
            bad.append(f"{name}: did not finish loading ({type(e).__name__})")
        bad += [f"{name}: {p}" for p in page_checks(page, where)]
        bad += [f"{name}: {e}" for e in probe.flush(name)]
        if vp in PHONES or vp == "1920x1080":
            shot(page, f"page-{browser}-{vp}-{theme}-{name}")
    assert not bad, "\n".join(bad)
