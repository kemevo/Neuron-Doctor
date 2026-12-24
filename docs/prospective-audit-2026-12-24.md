# Prospective test: audit of the restart on 24 December 2026

The prospective test (frozen rules, commit b4389eb, started 23 December 2026
23:06:12 UTC) was restarted on 24 December at 10:44 UTC, so that it names its
five subnets explicitly before subnets 114, 44 and 80 were added to the
collector. This page records what was checked afterwards.

## Records kept

- The log had 718 records before the restart. Record 718 (the snapshot of
  subnet 102 at block 9,792,006, written 10:36:16 UTC) still has hash
  `6dfacbf50755137e…`, the value read before the restart, and record 719 names
  it as its predecessor. The hash chain verifies end to end and the sequence
  numbers run without a gap (767 records at the check, 11:20 UTC).
- No snapshot was logged twice, and the log holds subnets 13, 32, 61, 101 and
  102 only.

## Rules unchanged

- The container runs image `neuron-doctor:prospective`
  (`sha256:10683edd…`), built 23 December 23:05 UTC with
  `NEURON_DOCTOR_COMMIT=b4389eb`, the same image as before the restart.
- The manifest was last written at 23:06:12 UTC on 23 December: engine
  b4389eb, the same start blocks for the five subnets, horizon 48 hours.
  The recorder refuses to continue a log made by another commit.
- The only change is the command line: the five subnets are listed instead of
  being read from the database at start, the same five as in the manifest.

## The 18-minute delay

On restart the recorder steps through three days of history before the start
and the 11 hours already logged, without writing, to rebuild its state. That
took about 18 minutes at its 0.25 CPU limit, so the snapshots at blocks
9,792,053-9,792,054 (taken 10:44-10:45 UTC) were written at 11:02-11:03 UTC.
The same warm-up at the first start on 23 December took about 13 minutes.

Two evictions fell inside the delay (subnet 32 at block 9,792,043 and subnet
102 at block 9,792,028). Both had been warned in real time about two hours
earlier (written 09:15 UTC, escalated at 09:55 and 10:16 UTC), so the delay
did not change whether they count.

## Warnings written after the eviction no longer count

Until now the score matched warnings to evictions by block only. A snapshot
written late could then credit a warning for an eviction that had already
happened. The score now times each eviction exactly (the registration block of
the neuron that took the uid) and counts a warning only if it was written
before that moment.

Five evictions were counted as warned under the old rule but are not under
the new one. All five come from the first start on 23 December, not from this
restart: warnings that were open at the start (from data before it) were
written 7-13 minutes late during the first warm-up, after these neurons had
already been evicted (subnets 61, 101 and three on 102, between 23:12 and
23:17 UTC).

| Score at 11:20 UTC | Evictions | Warned | Recall |
| --- | ---: | ---: | ---: |
| By block only (old rule) | 161 | 150 | 93.2% |
| Written before the eviction (new rule) | 161 | 145 | 90.1% |

The figure published earlier on 24 December (137 of 148, 92.6%) used the old
rule. The site and README now show the new rule. The median lead time is
unchanged at 1.3 hours. Precision cannot be judged yet: no warning's 48 hours
have passed.

## What would avoid the delay next time

A restart replays the warm-up, so any future restart writes the next snapshot
10-20 minutes late. The rules stay frozen, so this is not changed; restarts are
avoided instead, and the new scoring rule keeps late writes from counting.
