# Browser tests

`tests/browser/` drives the live site with Playwright. A plain `pytest` skips them;
they run when `ND_BROWSER_BASE_URL` is set, normally from the manual GitHub Actions
workflow **browser-tests** (Actions tab → browser-tests → Run workflow). They only
read the public site and keep under 35 API requests a minute.

Screens are emulated in headless browsers. They are not tests on real phones.

## What is checked

- Screens 360x800, 390x844, 393x873, 412x915, 768x1024, 1366x768, 1920x1080, light
  and dark theme, in Chromium; WebKit on 390x844, 768x1024 and 1366x768.
- Home, Explore, Diagnosis, X-Ray, Survival Simulator, Timeline, Replay, Accuracy,
  API and Integrations: page loads, no console or page errors, no failed requests,
  no sideways scrolling, no raw `null`, `undefined` or `NaN`.
- Guided tour, every step: the highlighted part sits between the header and the
  tour panel (top-aligned when taller than that space), Next/Previous, both parts of
  step 6, the end screen's four links, keyboard (Home, arrows, Escape), Pause holding
  the clock, auto play duration.
- Touch: tapping the tour and typing a number into the simulator on a touch screen.
- A slow connection (400 ms latency, 50 kB/s): the tour shows a loading line first.

## Results, 24 December 2026

Run on the Contabo server in a throwaway container (1 CPU, 1 GB memory, no ports,
nothing of the host mounted but a copy of the tests), removed afterwards.

| | passed |
|---|---|
| Guided tour, 20 screen/theme/browser combinations | 20 |
| Pages, 20 combinations | 20 |
| Auto play (390x844 and 1920x1080) | 2 (76 s, 1 s of it waiting for data) |
| Pause / Previous, touch, slow connection | 3 |

Found and fixed during the run:

- An empty evidence value showed as `null` ("axon published on chain: null"); it now
  reads `none`.
- `/api/rca-accuracy` answered 404 until the first root cause measurement, which
  every browser logged as a failed request on the Accuracy page and in the tour; it
  now answers `{"available": false}` and the page says no result yet.
- On phones the header took three rows (about 137 px); the theme switch now sits
  beside the name, leaving two rows (about 88 px).

Not our code: Cloudflare injects its analytics beacon and, for headless browsers, a
bot-detection script; the site's CSP blocks both. Test harness notes: Playwright's
`wait_for_function` uses `eval`, which the CSP refuses, so the tests poll from
Python; WebKit reports the stylesheet Playwright injects while taking a screenshot,
which the tests drop.

## Phone menu, 25 December 2026

`test_menu.py` (Chromium, touch): at 320, 360, 390 and 412 px wide in both
themes the bar shows Explore, Replay, Accuracy and More, nothing is cut off and
the page does not scroll sideways; More holds Guided tour, Integrations, API and
GitHub, closes on Escape (focus back on More), on a tap outside and on a pick,
and looks active when the open page is one of its links. The home page's tour
button is above the fold at 360×800, and 768 and 1366 px keep every link in the
bar. All 11 passed; the tour and page tests also passed again with the new menu
at 360 light, 390 dark and 1366 light.
