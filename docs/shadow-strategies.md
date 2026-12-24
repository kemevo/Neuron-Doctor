# Shadow comparison of eviction-warning strategies

Run on 24 December 2026 over the recorded snapshots of subnets 13, 32, 61, 101
and 102 (about 1,120 snapshots each, 100 blocks apart, 4,560 scored
evictions). Command: `neuron-doctor strategies --out strategies.json`. The live
engine, its thresholds and the prospective test were not changed, and nothing
was sent to Telegram. Every strategy reads the same per-snapshot eviction-risk
readings; strategy A reproduces the replay exactly (tested).

| Strategy | Rule |
|---|---|
| A | Live rule: a warning opens after two risky readings in a row; critical opens at once. |
| B | A warning opens on the first risky reading. |
| C | Tiered: preliminary on the first risky reading, confirmed on the second, critical at once. Preliminary on the web only by default. |
| D | Adaptive by risk: first reading when the time left is 1.5 h or less, otherwise two. |
| E | Adaptive by change: first reading when the place in line moved 5+ places closer or the time left halved since the previous snapshot, otherwise two. |

D and E were fixed before the results were seen. These are in-sample numbers:
the thresholds were chosen on the same recording.

## All five subnets

Lead is to the last snapshot that still had the neuron (a lower bound), in
minutes; the snapshot interval is 20 minutes, so leads come in steps of 20.

| | A | B | C | D | E |
|---|---:|---:|---:|---:|---:|
| Recall | 92.3% | 93.9% | 93.9% | 92.9% | 93.0% |
| Precision per alert | 87.9% | 87.3% | 87.3% | 88.0% | 87.8% |
| Precision per incident | 86.1% | 84.8% | 84.8% | 86.1% | 85.8% |
| Lead P10 / P25 / median / P75 / P90 | 20 / 40 / 80 / 160 / 460 | 20 / 60 / 120 / 180 / 600 | as B | 20 / 60 / 80 / 160 / 480 | 20 / 60 / 100 / 160 / 500 |
| Warned at least 30 / 60 / 120 min ahead | 76% / 68% / 32% | 82% / 76% / 48% | as B | 79% / 70% / 33% | 79% / 71% / 33% |
| Unnecessary warnings per hotkey-week | 0.371 | 0.439 | 0.439 (web) | 0.385 | 0.390 |
| Warnings that cleared by themselves | 13.9% | 15.2% | 15.2% | 13.9% | 14.2% |
| Telegram messages (15 days, every miner) | 11,366 | 13,027 | 11,366 | 11,779 | 11,827 |

C's detection columns are its preliminary tier; its confirmed tier is A. With
preliminary warnings also sent to Telegram, C's load rises by 44-61% per
subnet (for example 2,660 to 3,828 on subnet 13).

## Per subnet

| Subnet | Recall A → B | ≥60 min A → B | Median lead A → B | Precision per incident A → B | Unnecessary/hkw A → B |
|---|---|---|---|---|---|
| 13 | 86.1% → 88.8% | 56% → 63% | 80 → 120 | 74.9% → 73.8% | 0.748 → 0.913 |
| 32 | 97.3% → 97.6% | 65% → 77% | 80 → 100 | 83.1% → 81.3% | 0.495 → 0.584 |
| 61 | 98.6% → 98.9% | 89% → 93% | 100 → 120 | 96.7% → 96.5% | 0.098 → 0.107 |
| 101 | 90.0% → 90.3% | 81% → 85% | 100 → 120 | 84.2% → 82.5% | 0.517 → 0.592 |
| 102 | 89.5% → 93.7% | 49% → 58% | 60 → 80 | 100% → 100% | 0 → 0 |

D and E sit between A and B on every subnet; on subnet 102 D gives 91.8% and
E 92.1% recall at A's precision.

## Why warnings were late (strategy A)

Evictions warned less than 60 minutes ahead, or not at all. Each case has one
primary cause, checked in this order: immunity just ended; a registration burst
moved it 5+ places (at least max(3, half the places moved) new registrations
in that interval); its emission fell behind (5+ places with fewer new
registrations than that); the second reading delayed the warning; other.

| Subnet | Late + missed | Immunity ended | Registration burst | Emission rank change | Two-reading rule | Other |
|---|---:|---:|---:|---:|---:|---:|
| 13 | 267 + 125 | 28 | 10 | 195 | 41 | 118 |
| 32 | 295 + 25 | 51 | 0 | 156 | 71 | 42 |
| 61 | 89 + 13 | 15 | 5 | 9 | 55 | 18 |
| 101 | 78 + 92 | 18 | 0 | 26 | 29 | 97 |
| 102 | 371 + 96 | 0 | 96 | 12 | 241 | 118 |
| All | 1,100 + 351 | 112 | 111 | 398 | 437 | 393 |

Counted as any cause rather than primary, the two-reading rule delayed 681 of
the 1,451 cases by at least one snapshot. "Other" is mostly a steady slide
caught late, or a neuron already in the zone when its registration was first
seen.

## Adaptive monitoring

A follow-up snapshot 10 or 25 blocks after a first risky reading cannot be
evaluated from this recording: it has one snapshot every 100 blocks, and the
replay does not invent readings in between.

Cost, from the same data: a new pending warning (any miner) appears in 40% of
snapshots on subnet 102 and 62-78% on the others, so following every miner up
would add 29-56 reads per subnet per day to the 72 regular ones (+40-78%). A
subnet read takes 2.3-2.9 s median (p95 4.7-8.1 s, no failures in two days),
so a 10-block (2-minute) follow-up fits in time; the limit is the public RPC
endpoint's request budget, not CPU. Following up only watched hotkeys costs
almost nothing.

To measure the benefit, a separate experimental collector would record
subnets 13 and 102 (most late cases) every 25 blocks for 7 days into its own
database, with no alerts, then replay A with and without a 25-block follow-up
on that data. That adds about 24 reads an hour to today's 15 (2.6 times the
read volume) and a second database of about twice the space those two subnets
take in the main one today (four times the snapshots, for half the days).

## What was adopted (24 December 2026)

Strategy C is live as a separate tier; the rule that opens warnings (A) and
the prospective test are unchanged.

- The web and the API mark a non-critical eviction warning as `preliminary`
  (first snapshot in the warning zone) or `confirmed` (the snapshot before was
  in it too, same registration): `eviction_risk.stage` in the diagnosis and
  `warning_stage` in the subnet and portfolio rows, with an "Early warning"
  filter in the subnet table.
- Telegram still gets confirmed and critical warnings only. Setting
  `telegram.preliminary_warnings: true` in the config also sends a
  "🟡 early warning, not confirmed yet" message on the first reading.
