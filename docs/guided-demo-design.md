# Guided demo: design and how it was built

Status: live since 24 Dec 2026 at https://neurondoctor.mmcpro22.xyz/#/tour (first
release commit caf706a). This file began as the proposal; the sections below are
the design as built, with what changed during testing listed at the end.

## Why

Explore shows 13 features side by side. A judge who has never run a miner does
not know where to start. A short guided tour walks through the strongest seven,
in the real interface, in about 75 seconds of reading.

## Rules

- It runs on the real pages. No mock screens, no recorded video, no new API.
- Each step names its case: subnet, UID, and whether it is live or recorded.
  Two steps show the same miner only when they really are the same miner, and
  the panel says so ("same miner as step 1"). A different miner is labelled
  "a different miner".
- No autoplay by default. Next, Previous and Exit; Esc exits; arrow keys move.
  An optional Play mode advances every 10 seconds, for recording the final video.
- The step is kept in the address (`?tour=3`), so a refresh or a shared link
  opens the same step.

## The seven steps

| # | Page (existing route) | Highlighted area | Case shown | Reading time |
|---|---|---|---|---|
| 1 | Diagnosis | verdict, place in line, time left | live critical miner from /api/explore (e.g. SN13 UID 215) | 10 s |
| 2 | Diagnosis, same page | "Likely causes, with evidence" | same miner as step 1 | 10 s |
| 3 | Validator X-Ray, pinned to a block | the stopped validators and the concentration table | recorded case SN102 UID 68, pinned block (a different miner) | 10 s |
| 4 | Survival simulator | the emission slider and the result | live at-risk miner (a different miner, or the same as step 1 if that is the only one) | 10 s |
| 5 | Real incident replay | play button and the warning marks | recorded mainnet incident | 15 s |
| 6 | Accuracy | replay recall and the frozen forward test | whole-site figures | 10 s |
| 7 | Explore, "Use it elsewhere" | ask command and MCP setting | live hotkey from step 1 | 10 s |

When a live pick is missing (for example no miner is in the warning zone), the
step uses the recorded incident instead and says so.

## How it is built

- About 150 lines in app.js: a step list (route, CSS selector, title, one
  sentence, case label), a panel that floats at the bottom of the screen (a
  bottom sheet on phones), and an outline on the highlighted element.
- About 40 lines of CSS. Works within the current Content-Security-Policy (no
  inline styles or scripts).
- Entry points: "Start the guided demo" on the home page and at the top of
  Explore.
- Tests: the step list is checked against the routes the app knows, and a
  browser run at desktop and phone width.

## Work estimate

About half a day: 3 to 4 hours of building and 1 to 2 hours of checking on
phone and desktop. It does not touch the collector, the forward test, the
experiment or the alert rules.

## Risks

- A highlighted element can be missing when data is missing; the step then
  shows without a highlight.
- Live cases change between visits; each step shows its case label, so a
  judge never sees two miners presented as one story.


## What changed while building and testing (24 Dec 2026)

- The panel is a compact bar across the bottom (a bottom sheet on phones), and the
  page scrolls the highlighted elements into the space above it, so the panel does
  not cover the data it explains.
- Step 6 has two parts, shown as "6 / 7 · Historical replay" and
  "6 / 7 · Prospective test": in auto play the highlight moves half-way through,
  in interactive mode the first Next moves to the second part.
- Pages pinned to a block head with the block, not the miner's current UID (the
  step 1 miner has registered again since, under another UID).
- The X-Ray step separates a validator's own weight (0.25 each) from the miner's
  support (the five together gave 100% of it).
- Measured: auto play 76 s, of which 1 s waiting for data; step 1 ready 1.76 s on
  the first visit after a deploy, 0.94 s on a repeat visit (docs/performance.md).
