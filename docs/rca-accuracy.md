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

## The check uses only later data

Diagnosis and check never share a snapshot. The check reads the snapshots in
the 12 hours after the event; each cause implies something about them:

| Cause named | Holds if, later | Contradicted if, later |
| --- | --- | --- |
| The whole subnet dropped | the miner's share of the subnet's miner emission stays at 80% of before or more (median) | that share falls below 50% of before |
| Validators stopped weighting it (or its axon is gone) | for three snapshots in a row, earnings stay below half of before and fewer than half the validators weight it | for three snapshots in a row, earnings are back to 80% of before while fewer than half the validators weight it |
| Other miners score higher | at least 80% of the validators still weight it and its share stays below 80% of before (medians) | fewer than half the validators weight it (they left, which is another cause) |

Anything else is "cannot tell", including fewer than three later snapshots or
a miner evicted before three. A drop with no cause named is counted on its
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
