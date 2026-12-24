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

## Go-to-market (290 characters)

First users are miner operators on the subnets we record, reached through
subnet Discords and the free live site, which needs no install. Teams that run
many hotkeys self-host the Docker image with Telegram alerts. Next: more
subnets, alerts for visitors, and a paid hosted tier for fleets.

## What makes it different (261 characters)

It is the only tool we found that measures its own eviction warnings against
what really happened: a 15-day replay plus a frozen prospective test that logs
each warning when it is made. The numbers, including the weak subnet 13, are
public on the accuracy page.
