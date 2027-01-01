# Pitch and go-to-market text

Drafts for the HackQuest final form (300-character fields). Figures as of
31 December 2026 (docs/measurements-2026-12-31.md); update them from the accuracy
page before submitting.

## One line (under 100 characters)

Neuron Doctor tells a Bittensor miner why it earns less and warns before it is deregistered.

## Problem (298 characters)

A Bittensor miner can lose its slot within hours of a drop in emission, and the
chain gives no warning. Operators find out after the stake and registration fee
are gone, then piece together the cause from raw metagraph data. Existing
dashboards show the numbers but not the reason or the time left.

## Solution (298 characters)

Neuron Doctor reads public chain data every 20 minutes on 14 subnets, ranks the
likely causes of a miner's drop with on-chain evidence, shows its place in the
eviction line and the time left, and alerts on Telegram. Other subnets are
checked on demand. It warned of 92% of 4,474 recorded evictions.

## Go-to-market (274 characters)

First users are miner operators, reached through subnet Discords and the free
live site, which needs no install and checks any subnet on demand. Teams that
run many hotkeys self-host the Docker image with Telegram alerts. Next: a
published package and more recorded subnets.

## What makes it different (290 characters)

Others rank eviction risk too. Neuron Doctor logs each warning before the
outcome, under rules frozen on 23 Dec: 94% of 2,063 evictions warned, a median
1.7 hours ahead. Its root causes are checked the same way: 209 of 234 confirmed
by later data, none contradicted. All numbers are public.

(Figures from the measurements of 31 December 2026. The 94% leaves out the 55
evictions in the 30 Dec chain-halt data gap; with them it is 92.5% of 2,118.
Root causes: 16 of the 234 were inconclusive and 9 had no cause named; 181 are
on subnet 61. Update the figures before submitting. Preflight covers every subnet
with 1- and 7-day probabilities and publishes held-out accuracy, so no "only
tool" claim is made.)

## HackQuest project page: suggested updates

Compared with the page as published on 24 December 2026. The page is the owner's
to change, with the final version; these are only suggestions (updated 1 Jan 2027).

| Field | Now | Suggested |
| --- | --- | --- |
| Description, measured paragraph | "about 15 days of mainnet data on five subnets" | "15 days of recorded mainnet history on five subnets (92% of 4,474 evictions warned), and a forward test with rules frozen on 23 Dec: 94% of 2,063 new evictions warned, a median 1.7 hours ahead. Fourteen subnets are recorded now; any other can be checked on demand." |
| Description, features | no mention of early warnings, install or other subnets | add: "an early warning on the web one snapshot before the confirmed alert", "`neuron-doctor ask <hotkey>` and an MCP server answer from the live site with nothing to set up" and "on-demand diagnosis of any subnet the collector does not record" |
| Progress, Done | ends with "public API, MCP server" | add: "early warnings, 14 recorded subnets including the judges' 114, 44 and 80, on-demand checks for any subnet, root causes checked on new data (209 of 234 confirmed, none contradicted), forward test results, ask/MCP against the live site" |
| Progress, In progress | "more subnets, one-command install, measuring how often the root cause analysis is right, prospective test results, final video" | "PyPI and Docker release, final video" |
| Prize track | not shown on the page | check that Developer Tools and Infrastructure is selected |
| Demo video | heading present, no player found in the page text | open the page and check that the video plays |

The replay figures (92%, 4,474, 88%) have not changed. Update the forward test
and root cause figures from the accuracy page before the final submission.
