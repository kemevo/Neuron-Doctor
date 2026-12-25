"""Browser tests of the live site with Playwright (Chromium and WebKit, emulated screens).

They run only when ND_BROWSER_BASE_URL is set, e.g. from the manual GitHub Actions
workflow .github/workflows/browser-tests.yml; a plain ``pytest`` skips them. They
only read the public site and pace themselves under its rate limit (60 API requests
a minute per address). Emulated screens are not real phones.

Findings go to $ND_BROWSER_OUT/report.json and report.md, screenshots to shots/.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from collections import deque
from pathlib import Path

import pytest

BASE = os.environ.get("ND_BROWSER_BASE_URL", "").rstrip("/")
if not BASE:
    collect_ignore_glob = ["test_*.py"]

OUT = Path(os.environ.get("ND_BROWSER_OUT", "browser-report"))
BROWSERS = [b for b in os.environ.get("ND_BROWSERS", "chromium").split(",") if b]
VIEWPORTS = {
    "360x800": (360, 800), "390x844": (390, 844), "393x873": (393, 873),
    "412x915": (412, 915), "768x1024": (768, 1024), "1366x768": (1366, 768),
    "1920x1080": (1920, 1080),
}
PHONES = {"360x800", "390x844", "393x873", "412x915"}
# WebKit runs on fewer screens to stay inside the rate limit.
WEBKIT_VIEWPORTS = ["390x844", "768x1024", "1366x768"]
THEMES = ["dark", "light"]
API_PER_MINUTE = int(os.environ.get("ND_API_PER_MINUTE", "35"))

_api_times: deque = deque()
FINDINGS: list[dict] = []
TIMINGS: dict[str, float] = {}
# Known and accepted: Cloudflare injects its analytics beacon, which our CSP blocks.
# Cloudflare also injects an inline bot-detection script (challenge-platform) for
# headless browsers, which the CSP blocks too; test_pages checks that every inline
# script on the page is Cloudflare's.
IGNORED_CONSOLE = re.compile(r"cloudflareinsights|beacon\.min\.js|Refused to execute inline script|"
                             r"Refused to execute a script because its hash")


def cases():
    out = []
    for b in BROWSERS:
        for vp in (WEBKIT_VIEWPORTS if b == "webkit" else VIEWPORTS):
            for theme in THEMES:
                out.append(pytest.param(b, vp, theme, id=f"{b}-{vp}-{theme}"))
    return out


def _log(name: str, row: dict) -> None:
    """Also written as it happens, so a run that is cut short keeps what it found."""
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / name, "a") as f:
        f.write(json.dumps(row) + "\n")


def finding(severity: str, where: str, what: str) -> None:
    row = {"severity": severity, "where": where, "what": what}
    FINDINGS.append(row)
    _log("findings.jsonl", row)


def pytest_runtest_logreport(report):
    if report.when == "call" or report.outcome != "passed":
        _log("results.jsonl", {"test": report.nodeid, "when": report.when,
                               "outcome": report.outcome, "seconds": round(report.duration, 1)})


def throttle() -> None:
    """Wait until fewer than API_PER_MINUTE API requests were made in the last minute."""
    while True:
        now = time.time()
        while _api_times and _api_times[0] < now - 60:
            _api_times.popleft()
        if len(_api_times) < API_PER_MINUTE:
            return
        time.sleep(61 - (now - _api_times[0]))


PROBES: dict[int, Probe] = {}


class Probe:
    """Watches one page: console errors, page errors and failed requests."""

    def __init__(self, page, label: str):
        self.page, self.label = page, label
        self.errors: list[str] = []
        PROBES[id(page)] = self
        page.on("console", self._console)
        page.on("pageerror", lambda e: self.errors.append(f"page error: {e}"))
        page.on("request", self._request)
        page.on("response", self._response)
        page.on("requestfailed", self._failed)

    def _console(self, msg):
        if msg.type in ("error", "warning") and not IGNORED_CONSOLE.search(msg.text):
            self.errors.append(f"console {msg.type}: {msg.text[:200]}")

    def _request(self, req):
        if "/api/" in req.url and req.url.startswith(BASE):
            _api_times.append(time.time())

    def _response(self, res):
        if res.url.startswith(BASE) and res.status >= 400:
            self.errors.append(f"HTTP {res.status} {res.url[len(BASE):][:120]}")

    def _failed(self, req):
        if req.url.startswith(BASE):
            self.errors.append(f"request failed: {req.url[len(BASE):][:120]} {req.failure}")

    def flush(self, where: str) -> list[str]:
        errs, self.errors = self.errors, []
        for e in errs:
            finding("high", f"{self.label} {where}", e)
        return errs


def page_checks(page, where: str) -> list[str]:
    """Problems any page should not have: sideways scrolling and raw null/undefined/NaN."""
    problems = []
    w = page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
    if w[0] > w[1] + 1:
        widest = page.evaluate("""() => {
          let best = null, max = window.innerWidth;
          for (const el of document.querySelectorAll('main *')) {
            const r = el.getBoundingClientRect();
            if (r.right > max + 1 && getComputedStyle(el).position !== 'fixed') {
              max = r.right; best = el.tagName.toLowerCase() + '.' + [...el.classList].join('.');
            }
          }
          return best;
        }""")
        problems.append(f"page scrolls sideways ({w[0]} > {w[1]} px), widest: {widest}")
    text = page.evaluate("document.querySelector('main') ? document.querySelector('main').innerText : ''")
    for word in ("undefined", "NaN", "null"):
        for m in re.finditer(rf"(?<![\w-]){word}(?![\w-])", text):
            ctx = text[max(0, m.start() - 40): m.end() + 20].replace("\n", " ")
            problems.append(f"shows '{word}': …{ctx}…")
            break
    for p in problems:
        finding("medium", where, p)
    return problems


def shot(page, name: str) -> None:
    (OUT / "shots").mkdir(parents=True, exist_ok=True)
    # Playwright injects a stylesheet while it takes a screenshot; WebKit reports the
    # CSP refusing it. That message is the test's own, so it is dropped here.
    probe = PROBES.get(id(page))
    before = len(probe.errors) if probe else 0
    page.screenshot(path=str(OUT / "shots" / f"{name}.png"), caret="initial")
    page.wait_for_timeout(100)
    if probe:
        probe.errors[before:] = [e for e in probe.errors[before:]
                                 if "Refused to apply a stylesheet" not in e]


@pytest.fixture(scope="session")
def tour_cases():
    """The recorded cases the guided tour uses (fixed blocks, so the pages do not change)."""
    throttle()
    _api_times.append(time.time())
    req = urllib.request.Request(BASE + "/api/tour", headers={"User-Agent": "nd-browser-tests"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)["cases"]


@pytest.fixture(scope="session")
def pw():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        yield p


@pytest.fixture(scope="session")
def browsers(pw):
    opened = {}

    def get(name):
        # One browser per engine for the whole run; each test gets its own context.
        if name not in opened:
            opened[name] = getattr(pw, name).launch()
        return opened[name]

    yield get
    for b in opened.values():
        b.close()


@pytest.fixture
def open_page(browsers):
    """open_page(browser, viewport, theme, touch=False) -> (page, probe)"""
    contexts = []

    def make(browser: str, vp: str, theme: str, touch: bool = False):
        w, h = VIEWPORTS[vp] if vp in VIEWPORTS else map(int, vp.split("x"))
        ctx = browsers(browser).new_context(
            viewport={"width": w, "height": h}, is_mobile=touch and browser == "chromium",
            has_touch=touch, color_scheme=theme, reduced_motion="reduce")
        ctx.add_init_script(f"localStorage.setItem('nd-theme', '{theme}')")
        contexts.append(ctx)
        page = ctx.new_page()
        page.set_default_timeout(30000)
        return page, Probe(page, f"{browser} {vp} {theme}")

    yield make
    for c in contexts:
        c.close()


def wait_js(page, expr: str, timeout: int = 30000) -> None:
    """Wait until the JavaScript function `expr` returns something truthy.

    Polled from Python with page.evaluate, because Playwright's wait_for_function
    evaluates strings with eval, which the site's CSP (no 'unsafe-eval') refuses."""
    end = time.time() + timeout / 1000
    while True:
        try:
            if page.evaluate(f"({expr})()"):
                return
        except Exception:  # noqa: BLE001 - the page may be navigating
            pass
        if time.time() > end:
            raise TimeoutError(f"timed out after {timeout} ms waiting for {expr[:90]}")
        page.wait_for_timeout(200)


def goto(page, path: str) -> None:
    throttle()
    page.goto(BASE + path, wait_until="domcontentloaded")


def settle(page, timeout: int = 20000) -> None:
    """Wait until the page has replaced its loading placeholders."""
    wait_js(page,
            "() => document.querySelector('main') && document.querySelector('main').children.length"
            " && !document.querySelector('main .skeleton')"
            " && !/^(Loading|Looking for)/.test(document.querySelector('main').innerText.trim())",
            timeout)
    page.wait_for_timeout(300)


def pytest_sessionfinish(session, exitstatus):
    OUT.mkdir(parents=True, exist_ok=True)
    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    FINDINGS.sort(key=lambda f: (order.get(f["severity"], 9), f["where"]))
    (OUT / "report.json").write_text(json.dumps({"base": BASE, "findings": FINDINGS,
                                                 "timings": TIMINGS}, indent=1))
    lines = [f"# Browser test report for {BASE}", "",
             "Emulated screens in headless browsers, not real phones.", ""]
    if TIMINGS:
        lines += ["## Timings", ""] + [f"- {k}: {v}" for k, v in sorted(TIMINGS.items())] + [""]
    lines += ["## Findings", ""] + ([f"- **{f['severity']}** · {f['where']}: {f['what']}"
                                     for f in FINDINGS] or ["- none"])
    (OUT / "report.md").write_text("\n".join(lines) + "\n")
