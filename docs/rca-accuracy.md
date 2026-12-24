# Is the named cause right?

Root cause analysis names likely reasons for a drop in a miner's emission. This
page says how often the first reason it names agrees with a separate,
quantitative split of each real drop. `neuron-doctor rca-accuracy` reproduces
it from recorded data; the live summary is on the
[accuracy page](https://neurondoctor.mmcpro22.xyz/#/accuracy).

## Events

An event is the first snapshot where a miner's emission is at least 30% below
its own median a day earlier, the same comparison the diagnosis reports. Only
the same registration counts: a re-registered hotkey is a new neuron. The drop
must have weights stored at that snapshot and a day earlier. While the drop
lasts it is one event; a new event starts only after the miner recovers.

Each event is diagnosed exactly as the site would have diagnosed it then, from
the history recorded up to that block. The answer is the first cause in the
list that explains a drop: the whole subnet dropped, validators stopped
weighting it (or its axon is gone), or other miners score higher.

## Reference

A different calculation on the same snapshots:

1. **Subnet or miner.** The drop is split into the change in the subnet's total
   miner emission and the change in the miner's share of it (logarithms, so the
   two parts add up). If the subnet's part is half the drop or more, the
   reference is *the whole subnet dropped*.
2. **Which validators.** Otherwise the miner's stake-weighted support (each
   validator's share of stake times its normalised weight on the miner) is
   compared with a day earlier. If validators that weighted the miner then and
   give it nothing now account for half the lost support or more, the
   reference is *validators stopped*; otherwise *smaller share from the same
   validators*.

The support model ignores Yuma consensus clipping, so it is only an
approximation of incentive. How closely its change follows the miner's real
change in share is reported as a correlation.

## What it does and does not show

Both sides read the same public chain data. Agreement shows that the
diagnosis's rules name the reason the weight arithmetic points to; it is not
a check against what the miner's operator knew (a crashed server, a bad
release). A drop with no cause named counts against coverage, not as wrong.
The baseline is a guess that always names the most common reference cause.

## Data it needs, and when results come

The reference needs every validator's weights at the drop and a day before it.
The collector has stored them with each snapshot since block 9,786,067
(23 December 2026, about 14:45 UTC); the 15 days recorded before that hold
emissions but no weights, so they cannot be used (and the diagnosis itself
could not name validator causes there either). The first events can be scored
from the evening of 24 December, a first result is planned for 26 December and a full week
on 31 December. Until then the accuracy page leaves this section out rather
than show a number from a few hours of data.
