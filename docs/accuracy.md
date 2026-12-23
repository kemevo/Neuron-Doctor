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
3. A **deregistration** is a UID whose hotkey changed between two snapshots.
4. **Warned before** counts deregistrations that had an open eviction warning
   within the 48 hours before. **Lead** is the time from the first such
   warning to the snapshot where the hotkey was gone.
5. An eviction warning is **unneeded** when its hotkey was still registered 48
   hours later. They are reported per hotkey-week so subnets of any size compare.

Warnings that fire while the hotkey is immune, and subnets that are not full,
are handled by the same rules as live: neither can lead to an eviction warning.

## Choosing the threshold

Subnets 13 and 32, 14 days each (737 and 802 deregistrations):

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

## Known limits

- The time estimate uses the last three days' registration rate; when
  registrations slow down, a neuron lasts longer than estimated.
- A neuron can go from safe to evicted between two snapshots when many
  registrations land at once. Twenty-minute snapshots bound how early such a
  case can be seen.
- Owner-immune UIDs are approximated from the subnet's owner hotkey and limit.
