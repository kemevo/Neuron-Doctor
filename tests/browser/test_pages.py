"""Every main page on every screen and theme: loads, no errors, no sideways scroll,
no raw null/undefined/NaN."""

from __future__ import annotations

import pytest

from .conftest import PHONES, cases, finding, goto, page_checks, settle, shot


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
        if name == "home":
            inline = page.evaluate("[...document.scripts].filter((s) => !s.src).map((s) => s.text)")
            other = [t[:80] for t in inline if "challenge-platform" not in t and "__CF$cv$params" not in t]
            if other:
                bad.append(f"home: inline script that is not Cloudflare's: {other}")
            elif inline:
                finding("info", where, "Cloudflare injects a bot-detection inline script; the CSP blocks it (not our code)")
        if vp in PHONES or vp == "1920x1080":
            shot(page, f"page-{browser}-{vp}-{theme}-{name}")
    assert not bad, "\n".join(bad)
