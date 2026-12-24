"""The guided tour on every screen and theme: each step loads, the panel does not
cover what it explains, the controls and keyboard work, the end screen has its four
links; auto play is timed."""

from __future__ import annotations

import re

import pytest

from .conftest import TIMINGS, cases, finding, goto, page_checks, shot, throttle, wait_js

STEPS = 7


def visible_check(page) -> str | None:
    """None when the highlighted elements sit in the space between header and panel
    (wholly when they fit, from their top when they are taller than that space)."""
    r = page.evaluate("""() => {
      const hl = [...document.querySelectorAll('.tour-hl')];
      if (!hl.length) return {none: true};
      const rs = hl.map((x) => x.getBoundingClientRect());
      const head = document.querySelector('.top') ? document.querySelector('.top').getBoundingClientRect().bottom : 0;
      const panel = document.querySelector('.tour').getBoundingClientRect().top;
      return {top: Math.min(...rs.map((x) => x.top)), bottom: Math.max(...rs.map((x) => x.bottom)), head, panel};
    }""")
    if r.get("none"):
        return "nothing is highlighted"
    room = r["panel"] - r["head"]
    height = r["bottom"] - r["top"]
    if height <= room:
        if r["top"] < r["head"] - 4 or r["bottom"] > r["panel"] + 4:
            return (f"highlight not fully visible: {r['top']:.0f}-{r['bottom']:.0f} px, "
                    f"free space {r['head']:.0f}-{r['panel']:.0f} px")
    elif not (r["head"] - 4 <= r["top"] <= r["head"] + 60):
        return f"tall highlight does not start at the top of the free space ({r['top']:.0f} px)"
    if room < 120:
        return f"only {room:.0f} px left between header and panel"
    return None


def wait_step(page, n: int) -> None:
    wait_js(page,
        f"() => document.querySelector('.tour') && "
        f"document.querySelector('.tour').innerText.includes('{n} / {STEPS}') && "
        f"document.querySelector('.tour-hl')", 30000)
    page.wait_for_timeout(1200)   # let the page scroll


@pytest.mark.parametrize("browser,vp,theme", cases())
def test_tour_interactive(open_page, browser, vp, theme):
    page, probe = open_page(browser, vp, theme)
    label = f"{browser} {vp} {theme}"
    bad = []
    goto(page, "/#/tour")
    for n in range(1, STEPS + 1):
        try:
            wait_step(page, n)
        except Exception as e:  # noqa: BLE001
            bad.append(f"step {n} did not get ready ({type(e).__name__})")
            break
        problem = visible_check(page)
        if problem:
            bad.append(f"step {n}: {problem}")
            finding("medium", f"{label} tour step {n}", problem)
        bad += [f"step {n}: {p}" for p in page_checks(page, f"{label} tour step {n}")]
        shot(page, f"tour-{browser}-{vp}-{theme}-step{n}")
        if n == 6:   # second part: the forward test
            throttle()
            page.get_by_role("button", name=re.compile("Next")).click()
            wait_js(page, "() => document.querySelector('.tour').innerText.includes('Prospective test')")
            page.wait_for_timeout(1200)
            problem = visible_check(page)
            if problem:
                bad.append(f"step 6b: {problem}")
                finding("medium", f"{label} tour step 6b", problem)
            shot(page, f"tour-{browser}-{vp}-{theme}-step6b")
        throttle()
        page.get_by_role("button", name=re.compile("Next|Finish")).click()
    if not bad:
        wait_js(page, "() => document.querySelector('.tour').innerText.includes('Done')")
        links = [a.inner_text() for a in page.locator(".tour a").all()]
        for want in ("Try a live miner", "Explore features", "View GitHub", "API documentation"):
            if want not in links:
                bad.append(f"end screen lacks '{want}'")
        shot(page, f"tour-{browser}-{vp}-{theme}-done")
        # keyboard: Home restarts, ArrowRight moves on, Escape leaves the tour
        page.keyboard.press("Home")
        wait_step(page, 1)
        throttle()
        page.keyboard.press("ArrowRight")
        wait_step(page, 2)
        page.keyboard.press("Escape")
        wait_js(page, "() => !document.querySelector('.tour')")
    bad += probe.flush("tour")
    assert not bad, "\n".join(bad)


@pytest.mark.parametrize("vp", ["390x844", "1920x1080"])
def test_tour_auto_play(open_page, vp):
    page, probe = open_page("chromium", vp, "dark")
    goto(page, "/#/tour/1/auto")
    wait_js(page, "() => /This auto play took/.test(document.querySelector('.tour').innerText)",
                           timeout=240000)
    text = page.locator(".tour").inner_text()
    m = re.search(r"took (\d+) s, of which (\d+) s waiting", text)
    total, waited = int(m.group(1)), int(m.group(2))
    TIMINGS[f"auto play {vp} dark"] = f"{total} s, {waited} s waiting for data"
    finding("info", f"auto play {vp} dark", f"took {total} s, {waited} s of it waiting for data")
    errs = probe.flush("auto play")
    assert 70 <= total <= 120, text
    assert not errs, errs


def test_pause_resume_previous(open_page):
    page, probe = open_page("chromium", "390x844", "dark")
    goto(page, "/#/tour/3/auto")
    wait_step(page, 3)
    page.get_by_role("button", name="Pause").click()
    page.wait_for_timeout(12000)            # longer than a step: the clock must hold
    assert "3 / 7" in page.locator(".tour").inner_text()
    page.get_by_role("button", name="Resume").click()
    page.get_by_role("button", name=re.compile("Previous")).click()
    wait_step(page, 2)
    assert not probe.flush("pause")
