# Pitch and go-to-market text

Drafts for the HackQuest final form (300-character fields). Figures as of
24 December 2026; update them from the accuracy page before submitting.

## One line (under 100 characters)

Neuron Doctor tells a Bittensor miner why it earns less and warns before it is deregistered.

## Problem (298 characters)

A Bittensor miner can lose its slot within hours of a drop in emission, and the
chain gives no warning. Operators find out after the stake and registration fee
are gone, then piece together the cause from raw metagraph data. Existing
dashboards show the numbers but not the reason or the time left.

## Solution (279 characters)

Neuron Doctor reads public chain data every 20 minutes, ranks the likely causes
of a miner's drop with on-chain evidence, shows its place in the eviction line
and the time left, and alerts on Telegram. On 4,474 real evictions it warned
92% beforehand, a median 1.3-2 hours ahead.

## Go-to-market (277 characters)

First users are miner operators on the subnets we record, reached through
subnet Discords and the free live site, which needs no install. Teams that run
many hotkeys self-host the Docker image with Telegram alerts. Next: on-demand
checks for any subnet and a published package.

## What makes it different (262 characters)

Others rank eviction risk too. Neuron Doctor warns hours ahead and logs each
warning before the outcome, under rules frozen on 23 Dec: 93% of 1,164
evictions warned, a median 1.7 hours ahead. The numbers, weak subnet 13
included, are public on the accuracy page.

(Figures from the live prospective test on 27 December 2026; update them before
submitting. Preflight covers every subnet with 1- and 7-day probabilities and
publishes held-out accuracy, so no "only tool" claim is made.)

## HackQuest project page: suggested updates

Compared with the page as published on 24 December 2026 (it matches the texts
written that morning). The page is the owner's to change; these are only
suggestions.

| Field | Now | Suggested |
| --- | --- | --- |
| Description, measured paragraph | "about 15 days of mainnet data on five subnets" | "about 15 days of mainnet data on five subnets (eight are recorded now; the three added on 24 December are not measured yet)" |
| Description, features | no mention of early warnings or install | add: "an early warning on the web one snapshot before the confirmed alert" and "`neuron-doctor ask <hotkey>` and an MCP server answer from the live site with nothing to set up" |
| Progress, Done | ends with "public API, MCP server" | add: "early warnings, eight recorded subnets including the judges' 114, 44 and 80, ask/MCP against the live site, release workflow" |
| Progress, In progress | "more subnets, one-command install, measuring how often the root cause analysis is right, prospective test results, final video" | "on-demand checks for any subnet, PyPI and Docker release, root cause accuracy (first results 26 December), prospective test results, final video" |
| Prize track | not shown on the page | check that Developer Tools and Infrastructure is selected |
| Demo video | heading present, no player found in the page text | open the page and check that the video plays |

The figures (92%, 4,474, 88%) are still the current replay figures. Update
them before the final submission if the accuracy page shows newer ones.
