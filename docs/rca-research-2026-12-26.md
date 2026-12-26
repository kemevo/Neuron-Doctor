# Root cause analysis: follow-up research (26 December 2026)

An independent review of `rca.py` and `rca_eval.py` raised five questions.
This file answers them. None of this changes the frozen v3 rules, thresholds or
the prospective check started at 14:28 UTC; the eviction forward test, alert
frequency and thresholds are untouched.

## 1. Is incentive sent to the subnet owner paid or burned?

Burned. In subtensor `distribute_dividends_and_incentives` (the same code at
the commit used by Chain Verification, `2e576278b0`, and on `main`), incentive
for any hotkey of the subnet owner's coldkey, plus the subnet owner hotkey, is
skipped and either recycled or burned according to the subnet's
`RecycleOrBurn` (unset means burn). The fraction withheld is stored on chain as
`MinerBurned`.

Read from the chain (head 9,808,074 and archive):

| Subnet | RecycleOrBurn | MinerBurned (chain) | Owner share (ours) |
| --- | --- | --- | --- |
| 13 at head | Burn | 0.707 | 0.712 |
| 13 at 9,766,202 | Burn | 0.716 | 0.718 |
| 32 at 9,763,216 | Burn | 0 | 0 |
| 32 at 9,763,316 | Burn | 1.0 | 1.0 |
| 32 at 9,766,416 | Burn | 1.0 | 1.0 |
| 61, 101 at head | Burn | 0 | 0 |
| 102 at head | Burn | 0.25 | 0.25 |

`MinerBurned` is written at the last epoch, our share at the snapshot, which
explains the half-point differences. The diagnosis wording was changed from
"the subnet owner's key took all miner emission" to "all miner emission was
burned at this block" (commit `dfc8799`). Verdicts do not read the wording, and
`RCA_VERSION` and thresholds are unchanged.

## 2. Validator identity, not only count

`rca_eval` compares how many validators weight a miner. A held count could hide
a full change of validators. Per-validator weights are stored only from block
9,786,066 (24 Dec 2026), after most of the 938 drops: only 5 of them have
weights before and after, all "other miners score higher", confirmed, with the
same validators still weighting the miner (80% or more kept).

Re-run with the shadow measure at 17:24 UTC (939 drops, one new): 13 drops
have weights before and after. The 9 confirmed as "validators stopped
weighting it" kept 0% of their earlier validators; the 4 confirmed as "other
miners score higher" kept 80% or more. None disagrees with its verdict. The 938
earlier drops got the same cause and verdict as in the 14:28 run.

From commit `9daae76` every drop records, by hotkey, what fraction of the
validators that weighted the miner before still weight it afterwards
(`shadow_validators`, and `shadow_validator_identity` in the totals). It is a
shadow figure: `verdict()` takes no identity input. The 31 December run reports
it next to the verdicts.

## 3. The miner pool figure

The pay per epoch for miners is derived, not read as one value:
emission / incentive, median, over UIDs that earn incentive and no dividends,
times the part of incentive that is not burned. Sampled every 50 snapshots, the
5th to 95th percentile of emission / incentive across those UIDs stayed within
1.4% of the median on subnets 13, 32 and 61 (median spread 0.1% to 0.7%); one
sample on subnet 101 reached 7.6%. Subnet 102 has only 3 or 4 such UIDs. The
site labels it "miner emission pool (derived)". A direct check against a chain
total is still open: no single storage value for the miner pool was found.

## 4. Subnet 61 at block 9,700,344 (102 drops with no cause named)

- 25 miners that were already registered (no new registrations among them)
  started earning incentive; they took 15.2% of the pool. The pool itself did
  not change (0.0%).
- The 131 miners paid both times went from 97.4% to 84.8% of the pool. Each of
  the 102 dropped miners kept 69.8% of its share (all within 0.698 to 0.699)
  and lost a median 30.1% of its emission.
- Validators weighting them: median 10 before, 9 at the drop.
- 12 hours later their share was 1.09 times the level at the drop.

No cause was named because "other miners score higher" needs a drop past 30%
and no fewer validators than before; half the drops are at −30.0% to −30.1%
and the count fell from 10 to 9. More miners being paid out of the same pool
(reward dilution) fits these figures. It is not a rule yet: one moment is too
little, and it will be judged after 31 December as context, not as a cause.

## 5. How the 938 drops are reported

Version 3 on the same 938 drops: 570 confirmed, 0 contradicted, 231
inconclusive, 137 with no cause named. Version 1: 341 confirmed, 305
contradicted, 155 inconclusive, 137 with no cause named. The Accuracy page
shows all four counts and no accuracy percentage. The rules were adjusted on
these drops, so only the prospective check is independent.
