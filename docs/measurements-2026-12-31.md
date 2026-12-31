# Measurements of 31 December 2026

Run on the server on 31 Dec 2026 between 07:00 and 07:20 UTC, with the scripts in
`scripts/analysis-2026-12-31/`. Alert rules, thresholds and the frozen tests were not
changed. Raw results are in the server's `data/` folder (`experiment-report-2026-12-31.json`,
`rca-2026-12-31.json`, `prospective-gap-2026-12-31.json`, `chain-verification.json`).

## The 30 Dec chain halt and data gap

The chain stopped after block 9,833,943 (06:22 UTC) and produced its next block at
09:50 UTC. The collector could not reach a public node again until 17:51 UTC, so the
recorded data jumps from block 9,833,943 (06:32 UTC) to 9,836,252 (17:51 UTC) on all
eight subnets: 2,309 blocks, about 7.7 hours of chain time, with no snapshot. The server
also restarted at 13:23 UTC (cause unknown); every container came back by itself, and the
forward test's log has no repeated or missing records (hash chain intact).

Every measurement below gives the figures with the gap kept apart.

## Frequent-sampling experiment (subnets 13 and 102 every 25 blocks)

Planned for 7 days, it stopped itself on 29 Dec at 01:55 UTC, as designed, after the main
collector recorded one failed read (a timeout on subnet 102 at 01:50 UTC). It covers
24 Dec 06:21 UTC to 29 Dec 01:50 UTC, about 4.8 days and 1,385 rounds. The live alert rule
was replayed on three sequences cut from the same data, so each eviction is the same
eviction in all three:

| | SN13 warned | SN13 lead | SN13 warning precision | SN102 warned | SN102 lead | Chain reads |
| --- | --- | --- | --- | --- | --- | --- |
| A: every 25 blocks | 265 of 283 (93.6%) | 2.2 h | 83.7% | 287 of 300 (95.7%) | 1.5 h | 4× |
| B: every 100 blocks (live) | 244 of 282 (86.5%) | 1.7 h | 84.4% | 272 of 300 (90.7%) | 1.0 h | 1× |
| C: B plus one reading 25 blocks after the first risky one | 255 of 283 (90.1%) | 2.0 h | 83.6% | 277 of 300 (92.3%) | 1.3 h | 1.4–1.6× |

SN102 had no unnecessary warnings in any sequence. On SN13, unnecessary warnings per
hotkey-week were 0.41 (A), 0.28 (B) and 0.36 (C).

How far to trust it: the comparison is paired (B and C are thinned from A), so the
direction is solid on both subnets. The size is from 4.8 days on two subnets, and
evictions that happen together are not independent, so treat +5 to +7 points for
25-block sampling, and about half of that for the single extra reading, as estimates.
No live rule was changed.

## Root cause analysis, second run (version 3, frozen 26 Dec 14:28 UTC)

Every drop of at least 30% in a miner's emission against its own median a day earlier,
diagnosed from the past only and checked only on the 12 hours of snapshots after it.

**Independent forward check** (drops after the freeze, none of them seen when the
thresholds were set; up to block 9,829,888):

| Cause named | Drops | Confirmed | Refuted | Cannot tell | Moments (confirmed / cannot tell) |
| --- | --- | --- | --- | --- | --- |
| Validators stopped weighting it | 77 | 67 | 0 | 10 | 19 (15 / 4) |
| Other miners score higher | 148 | 142 | 0 | 6 | 27 (22 / 5) |
| Whole subnet dropped | 0 | | | | |
| Subnet dropped and share fell | 0 | | | | |
| No cause named | 9 | | | | |
| **All** | **234** | **209** | **0** | **16** | |

181 of the 234 drops are on subnet 61, so counted per moment the sample is 46, not 234.
No subnet-wide drop happened after the freeze, so that cause is not yet tested forward.

**Near the gap** (later window reaching into it, or comparison window reaching back
over it), kept out of the figures above: 11 drops, 4 confirmed, 0 refuted, 4 cannot
tell, 3 no cause.

**Retrospective** (drops up to the freeze, on which version 3 was tuned; not an
independent test): 942 drops, 572 confirmed, 0 refuted, 231 cannot tell, 139 no cause.

**Validator identity (shadow measure, changes no verdict):** for "validators stopped",
54 forward drops had weight data; in 46 fewer than half of the earlier validators still
weighted the miner, in 8 at least 80% did, and 6 of those 8 were confirmed by the count
rule anyway (the count fell while the same validators stayed). For "other miners score
higher", all 114 with data kept at least 80% of their validators, so identity agrees.

**The 102 unexplained SN61 drops:** all 102 are one moment, block 9,700,344 (before the
freeze), the two-step dilution from 116 to 156 paid miners described in
`docs/rca-research-2026-12-26.md`. The new data adds one more unexplained SN61 drop
(block 9,822,376). One moment is one sample; it stays a case study, not a rule.

## Eviction forward test (frozen 23 Dec, subnets 13, 32, 61, 101, 102)

| | Evictions | Warned in advance | Incident precision | Median lead |
| --- | --- | --- | --- | --- |
| All evictions | 2,118 | 1,960 (92.5%) | 91.3% (1,859 of 2,037) | 1.67 h |
| Without the 55 that straddle the gap | 2,063 | 1,936 (93.8%) | 91.1% (1,856 of 2,037) | 1.67 h |

Per subnet without the gap: SN13 90.2%, SN32 97.8%, SN61 97.4%, SN101 96.1%, SN102 87.5%.
677 warnings were still inside their 48-hour window. The site's accuracy page scores the
live log, so it shows the "all evictions" figures.

## Chain verification, refreshed

9,482 snapshots on 14 subnets (the six added today have one snapshot each so far):
6,606 evictions, 7 hotkey swaps, none unexplained, and the eviction line computed from
the chain's own rule matches ours on every snapshot (0 of 9,482 differ). Of the 5,797
evicted past immunity, 69% were first in line when last seen and 89% in the first three.

## Changes made today

- Subnets 79, 24, 45, 142, 120 and 68 added to the collector (07:06 UTC); all 14 saved on
  the first run, in 37 seconds.
- The two text fixes approved on 29 Dec went live: the eviction close message for a miner
  still in immunity, and the same eviction block range in the daily report as in the alert.
- On-demand diagnosis of subnets the collector does not record (see README).
