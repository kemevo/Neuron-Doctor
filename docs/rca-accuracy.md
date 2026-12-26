# Does the named cause hold up?

Root cause analysis names likely reasons for a drop in a miner's emission. This
page says how they are checked. `neuron-doctor rca-accuracy` reproduces it from
recorded data; the summary is on the
[accuracy page](https://neurondoctor.mmcpro22.xyz/#/accuracy).

## Events

An event is the first snapshot where a miner's emission is at least 30% below
its own median a day earlier, the change the diagnosis reports. Only the same
registration counts: a re-registered hotkey is a new neuron. While the drop
lasts it is one event; a new one starts only after the miner recovers.

Each event is diagnosed exactly as the site would have diagnosed it then, from
the history up to that block. Only events where the diagnosis had the
incoming-weight data it relies on, at the event and a day earlier, are used.
The answer is the first cause in its list that explains a drop.

## Version 2 of the subnet-wide cause (26 December 2026)

The first measurement (26 Dec, 938 drops) showed the "whole subnet dropped"
cause failing: 305 of its 386 drops were contradicted, but they came from four
moments only. Two things were wrong:

- The cause was judged from the subnet's median miner. On subnet 61 at block
  9,779,144 the median fell because the top 10 miners' share of miner pay went
  from 9% to 67% (normalised HHI 0.004 to 0.21) while the total stayed the same:
  most miners lost share, so "the whole subnet dropped" was wrong for them.
- On subnet 32 at block 9,763,316 the subnet paid miners nothing for several
  snapshots. Every miner's share then read as 0, which the check counted as
  contradicting the cause; it should have been "cannot tell" until the subnet
  paid miners again.

Version 2 and 3 (`RCA_VERSION` in `rca.py`, thresholds in `RCA_THRESHOLDS`, both
written into every result) judges the subnet from three figures together: the
miner's own emission change, the subnet's total miner pay per epoch, and the
miner's share of it.

- **Share** is the on-chain incentive: a UID's share of what the subnet pays
  miners. Validators that also mine are included; on subnet 13 about 70% of the
  incentive goes to UIDs that hold a validator permit, so "UIDs without a
  permit" is not the miners.
- **Total miner pay** is read from UIDs that earn incentive and no dividends
  (all of their emission is miner pay): emission / incentive, median. When no
  such UID exists the total cannot be read, and the diagnosis says so instead
  of naming a subnet cause.
- Total down 20% or more and the share held (80% or more of before): **the
  whole subnet dropped**. Total down and the share fell: **the subnet dropped
  and the share fell too**, shown with the miner's own causes. Nobody paid: a
  subnet-wide drop, said in those words.
- **Incentive sent to the subnet owner's UIDs is burned**, so those UIDs are
  left out of the miner pool (version 3, same day). The chain pays no incentive
  to hotkeys of the owner's coldkey; it burns it, or recycles it when the
  subnet's `RecycleOrBurn` is set to recycle (subtensor
  `distribute_dividends_and_incentives`, at the commit in Chain Verification).
  `RecycleOrBurn` reads Burn on subnets 13, 32, 61, 101 and 102, at the head and
  at the blocks below, and the chain's own `MinerBurned` value matches our
  owner share: subnet 13 about 0.71, subnet 102 0.25, subnet 32 1.0 from block
  9,763,316. On subnet 32 all of the incentive went to the owner's UIDs for 32
  snapshots, so every other miner earned nothing at once, and the diagnosis
  says that all miner incentive went to the owner's UIDs, which the chain burns
  or recycles by the subnet's setting. It says nothing about the owner being
  paid, because the owner is not.
- **The miner pool is derived from chain data**, not read as one value: the
  pay per epoch for miners is emission / incentive, median, over UIDs that earn
  incentive and no dividends, times the part of incentive that is not burned.
  Across those UIDs the median spread is 0.1% to 0.7%; the 5th to 95th
  percentile stayed within 1.4% on subnets 13, 32 and 61 and reached 7.6% on
  subnet 101, where newly registered UIDs with very small incentive differ by up
  to 32% because incentive is stored in steps of 1/65535. The median is not
  moved by them, but it is a derived figure, not a chain total. On
  subnet 102 only 3 or 4 UIDs qualify. Shares and HHI are among the miners
  that are paid.
- **Emission concentration** (top-10 share up 10 points or more and normalised
  HHI at least doubled, to 0.01 or more) is shown as context on the diagnosis,
  never as a cause: it happened alongside the drop and does not by itself show
  why. HHI is normalised by the number of UIDs, so a change in the number of
  miners does not move it on its own.

### Old and new on the same 938 drops (26 December)

| Cause | Version 1: drops (confirmed / contradicted / inconclusive) | Version 3 | Version 3 per moment | Version 3 per episode |
| --- | --- | --- | --- | --- |
| Whole subnet dropped | 386 (51 / 305 / 30), 8 moments | 187 (137 / 0 / 50) | 1 (1 / 0 / 0) | 1 (1 / 0 / 0) |
| Validators stopped weighting it | 165 (140 / 0 / 25) | 166 (140 / 0 / 26) | 95 (85 / 0 / 10) | 81 (73 / 0 / 8) |
| Other miners score higher | 250 (150 / 0 / 100) | 448 (293 / 0 / 155) | 103 (58 / 0 / 45) | 67 (39 / 0 / 28) |
| No cause named | 137 | 137 | | |

The 187 subnet-wide drops are one moment: subnet 32 at block 9,763,316, when
all of the incentive went to the owner's UIDs and was burned. Subnet 61 at 9,779,144 (120 drops)
is now "other miners score higher", with emission concentration as context.
The single contradicted case outside those (subnet 13, block 9,766,202, UID
131, −37%) had the subnet's total miner pay unchanged and its own share at 62%
of before; version 3 names other miners scoring higher, confirmed later.

Version 3 was written after looking at these same drops, so this comparison is
not an independent test: the prospective check below is. 102 of the 137 drops
with no cause named are one moment on subnet 61 (block 9,700,344), when the
number of miners earning incentive went from 116 to 156.

## The check uses only later data

Diagnosis and check never share a snapshot. The check reads the snapshots in
the 12 hours after the event; each cause implies something about them:

| Cause named | Holds if, later | Contradicted if, later |
| --- | --- | --- |
| The whole subnet dropped | the miner's share of the subnet's miner emission stays at 80% of before or more (median) | that share falls below 50% of before |
| Validators stopped weighting it (or its axon is gone) | for three snapshots in a row, earnings stay below half of before and fewer than half the validators weight it | for three snapshots in a row, earnings are back to 80% of before while fewer than half the validators weight it |
| Other miners score higher | at least 80% of the validators still weight it and its share stays below 80% of before (medians) | fewer than half the validators weight it (they left, which is another cause) |

Version 2 adds: subnet dropped and share fell holds if the share later stays
below 80% of before, and is contradicted if it is back to 95% or more. For both
subnet causes only later snapshots where the subnet pays miners are used.

Anything else is "cannot tell", including fewer than three later snapshots or
a miner evicted before three. "Cannot tell" is never counted as right or wrong.
Results are given per drop, per moment (one block of a subnet) and per episode
(moments up to 300 blocks apart), because miners that fall together are not
independent samples.

`neuron-doctor rca-prospective start` freezes the version and thresholds and
each subnet's head block; `rca-prospective score` then checks only drops after
those blocks, and refuses if the rules changed. It was started on 26 December
2026 at 14:28 UTC with version 3. A start with version 2 at 14:17 UTC was
replaced before it scored any drop, when the burn on subnet 32 was found;
its manifest is kept as `manifest-v2-replaced.json`. A drop with no cause named is counted on its
own. Drops whose 12 hours are not over yet are left out until they are.

## What it does and does not show

It shows whether what a cause predicts actually happens next, on data the
diagnosis could not have seen. It does not show what the operator knew (a
crashed server, a bad release), and a cause can hold up for the wrong reason.
Each cause type is reported separately with its count, so a small sample is
visible as one.

## Data it needs, and when results come

The diagnosis's validator causes need incoming-weight data, which the collector
has stored with each snapshot since block 9,786,067 (23 December 2026, about
14:45 UTC). With a day of baseline and 12 hours of later data, the first events
can be checked from 25 December. Runs are planned on 26 and 31 December 2026.
