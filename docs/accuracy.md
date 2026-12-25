# How accuracy is measured

Neuron Doctor's main promise is a warning before a deregistration, with few
warnings that turn out to be unnecessary. Replay mode measures both on recorded
mainnet data.

## Method

1. The collector records a snapshot of the whole subnet every 100 blocks
   (about 20 minutes). History before the collector started was read from an
   archive node, back to about 14 days, which is as far as its request budget
   allowed.
2. `neuron-doctor replay` feeds those snapshots, in order, through the same
   health checks and alert engine that run live, watching every hotkey on the
   subnet.
3. A **deregistration** is a UID whose hotkey changed between two snapshots,
   or whose hotkey stayed the same but registered again (a new registration
   block).
4. Everything is counted **per registration**, `(hotkey, registration block)`:
   a hotkey that is evicted and registers again starts a new life, and a
   warning from the earlier life does not count for a later eviction. (Until
   24 December 2026 warnings were matched by hotkey alone; the report keeps
   that count as `matched_by_hotkey` so the difference can be seen.)
   A deregistration is **scored** when that registration was seen in at least
   two snapshots and was past its immunity when last seen, or its immunity ran out
   before the next snapshot. The others are counted and reported as excluded,
   with the reason.
5. **Warned before** (recall) counts scored deregistrations that had an open
   eviction warning within the 48 hours before. **Lead** runs from the first
   such warning to when the hotkey went, which lies between the last snapshot
   that had it and the first without it, so it is reported as that range.
6. An eviction warning is **unneeded** when its hotkey was still registered 48
   hours later. They are reported per hotkey-week so subnets of any size compare.

Warnings that fire while the hotkey is immune, and subnets that are not full,
are handled by the same rules as live: neither can lead to an eviction warning.

## Choosing the threshold

Subnets 13 and 32, 14 days each (737 and 802 scored deregistrations; lead
measured to the first snapshot without the hotkey):

| Warn when expected within | Critical within | Warned before | Median lead | Unneeded per hotkey-week |
| --- | --- | --- | --- | --- |
| rank only (first version) | - | 64% / 77% | 1.3 h / 1.0 h | 0.31 / 0.18 |
| 0 h (critical only) | 1 h | 80% / 97% | 1.0 h / 1.0 h | 0.37 / 0.24 |
| **2 h (chosen)** | **1 h** | **83% / 97%** | **1.7 h / 1.3 h** | **0.71 / 0.47** |
| 3 h | 1.5 h | 89% / 99% | 4.0 h / 2.3 h | 1.10 / 0.71 |
| 6 h | 3 h | 94% / 99.5% | 12.3 h / 6.7 h | 2.0 / 1.5 |

Longer horizons warn earlier and more often, but past 2 hours the unneeded
warnings go over the target of one per hotkey-week on at least one subnet. The
2-hour rule was then checked on subnets 61, 101 and 102, with the results in
the README.

Reproduce:

```bash
neuron-doctor replay --netuid 13 --warn-hours 2 --critical-hours 1
```

## The 528 "immune" evictions

The first published table left out 528 of 4,364 deregistrations (12%) because
the hotkey was still immune, by the tool's reckoning, when last seen. The
`audit-evictions` command classified each one from the recorded snapshots:

| Case | Count |
| --- | ---: |
| Immunity ran out between the last snapshot and the next | 521 |
| Still immune beyond the next snapshot (all on subnet 61) | 7 |

So the chain's rule held: these neurons were evicted within minutes of their
immunity ending, because a fresh neuron with little emission is at the front
of the line the moment it becomes eligible. Their share was largest on subnet
101 (228 of 887). The tool now raises EVICTION_RISK before immunity ends when
the neuron would then be within the warned places, and replay scores these
evictions too. Recall on them: 99.6%. Recall on the others, by the old
definition: 91.5%, up from 91.1% (the new warning also fires earlier for some
of them). Unneeded warnings rose slightly, from 0.46–0.70 to 0.50–0.75 per
hotkey-week on the busiest subnets.

The audit also checked the eviction key. Ranked by emission, the evicted
neuron was first in line in 70% of the 3,836 evictions past immunity and within
the first three in 89%; ranked by the metagraph's `pruning_score` field, it
was rarely in the first ten. Emission is the right
key. On subnet 13, 127 of 752 evictions came from beyond tenth place: emissions
there are within a fraction of a percent of each other, so the order shuffles
every epoch and a place in line is a weak guide.

## The eviction rule, checked against the chain (25 Dec 2026)

`risk.py` follows subtensor's `get_neuron_to_prune`
(`pallets/subtensor/src/subnets/registration.rs`, read at RaoFoundation/subtensor
commit 2e576278b0 through bittensor.com's code view). Point by point:

| Chain | Neuron Doctor |
|---|---|
| Key: the `Emission` value of each UID | `emission_rao` from the metagraph |
| Ties: older registration block, then lower UID | same |
| Immune while `block - registered_at < immunity_period` | same |
| Validators: no special treatment | in the line like any neuron |
| Owner-immune: owner hotkey first, then the owner coldkey's oldest registrations, `ImmuneOwnerUidsLimit` in all | same since 25 Dec (before: highest emission, not oldest) |
| Prunes an immune neuron when 10 or fewer non-immune remain (`MinNonImmuneUids`) | same since 25 Dec (before: only when none remained) |
| No candidate at all: nobody is pruned and the registration fails (`NoNeuronIdAvailable`) | same since 26 Dec (before: the non-immune ones) |

`MinNonImmuneUids` read 10 and `ImmuneOwnerUidsLimit` read 1 on all eight
watched subnets at block 9801902.

Effect of the two corrections on the recording (6,541 full snapshots, eight
subnets): the line was identical in every snapshot, because no snapshot had 10
or fewer non-immune neurons and with a limit of 1 the owner-immune set is the
owner hotkey either way. So the replay recall above and the frozen prospective
test are unchanged by them.

Validators belong in the line: 88 of the 5,033 UID changes in the recording were
validators (73 on subnet 101). Seven of the 5,033 were not evictions: on subnet
61 a new hotkey took over the UID with the same coldkey and registration block,
and an archive node shows a `HotkeySwappedOnSubnet` event at each of those blocks.
`audit` and `replay` now count such a change as a hotkey swap, not a
deregistration; replay never scored those seven (they were inside immunity), so
recall is unchanged. That leaves 5,026 evictions and none unexplained. A miner-only line would not have ranked any of
them. Replay, alerts and the prospective test always used the full line; only
the home page's examples used a miner-only line until 25 Dec, which made their
places differ from the diagnosis. Nothing measured was affected.

Every surface now computes the place with the same function, `risk.line_rows`
(the store's fast Timeline path included), and `tests/test_rank_consistency.py`
checks that the home page, diagnosis, line, simulator, Timeline, Telegram's
daily report, CLI, MCP, Prometheus and the API agree on one snapshot that has
validators inside the line.

`neuron-doctor chain-verification --out chain-verification.json` writes all of
this as three separate checks (the rule, the observed evictions with their block
range, the code change), which the Accuracy page shows under "Chain verification".

## Prospective test

The replay above uses rules that were tuned on the same recorded data. The
prospective test measures them on blocks they have never seen:

- `neuron-doctor prospective run` follows the collector's database. Its first
  run writes `manifest.json` with the git commit and thresholds, and the head
  block of each subnet; only snapshots after those blocks are judged. It runs
  from its own Docker image built from that commit (`neuron-doctor:prospective`),
  so later deploys of the app do not change the rules, and it refuses to
  continue a log with any other commit.
- Every eviction warning is appended to `log.jsonl` the moment it is made, with
  the wall-clock time, the block, the registration and the place in line.
  Evictions and every processed snapshot are logged too. Each line carries the
  hash of the line before, so editing or removing a line later breaks the chain.
- It watches every miner and sends no notification.
- Before the start it steps through the three days of snapshots before the
  start block without writing, as the live engine has that history too. The
  eviction warnings that warm-up leaves open are written once, as
  `open_at_start`, so the first evictions after the start are not scored as
  missed.
- `neuron-doctor prospective score` reads the log alone. It uses the same
  per-registration rules as the replay; a warning whose 48 hours have not
  passed is **pending**, and gaps in the collector's snapshots are listed.

- The records of one snapshot are written in one go, completion record last,
  and a record already in the log (same kind, subnet, block and registration)
  is never written again. A crash in the middle of a snapshot, even one that
  leaves half a line, is followed on restart by exactly the records a run
  without the crash writes; a test kills the recorder at several points and
  compares the two logs.
- The score also gives the lead counted from the time each warning was
  written, next to the lead by blocks, and how long after its snapshot each
  warning was written. A snapshot processed late makes the first shorter, so
  it cannot make warnings look earlier than they were.

The web accuracy page shows the two results apart, and the prospective numbers
are never recomputed from the database.

### Test periods

Each period is kept as written; a new commit starts a new period in a new
folder, and the earlier folders stay on the server.

| Period | Commit | Started (UTC) | Why it ended |
|---|---|---|---|
| 1 | f3f44f1 | 2026-12-23 22:20 | Warnings already open at the start were not logged, so the first evictions scored as missed. |
| 2 | 7ecc63e | 2026-12-23 22:53 | Only the first subnet's open-at-start warnings were logged (a shared counter); a crash mid-snapshot could duplicate records. Ended with 4 records written, all at the start, before any new snapshot. |
| 3 | see the accuracy page | after period 2 | Running. |

## Known limits

- When emissions on a subnet are nearly equal, the place in line changes
  every epoch; the warning then relies more on the time estimate.
- 7 evictions of neurons still immune beyond the next snapshot (subnet 61)
  are not explained by the documented rule.
- The time estimate uses the last three days' registration rate; when
  registrations slow down, a neuron lasts longer than estimated.
- A neuron can go from safe to evicted between two snapshots when many
  registrations land at once. Twenty-minute snapshots bound how early such a
  case can be seen.
- Owner-immune UIDs are approximated from the subnet's owner hotkey and limit.
