"""Frequent-sampling experiment (SN13 and SN102 every 25 blocks): does sampling
more often help the eviction warning?

The same alert engine and rule as the live tool, on three snapshot sequences:
  A  every recorded snapshot (about every 25 blocks),
  B  the same data thinned to one snapshot per 100 blocks (the live collector),
  C  B plus one extra reading 25 blocks after each first risky reading.
Run: python -I experiment_report.py <experiment.sqlite> <out.json>
"""
import bisect
import json
import sys
import time

from neuron_doctor.alerts import AlertEngine
from neuron_doctor.replay import replay
from neuron_doctor.store import Store


def thinned(blocks, step=100):
    out, last = [], None
    for b in blocks:
        if last is None or b >= last + step:
            out.append(b)
            last = b
    return out


def run(store, netuid, keep, engine=None):
    keep = set(keep)
    snaps = (s for s in store.iter_snapshots(netuid) if s.block in keep)
    return replay(snaps, engine=engine)


def main(db, out):
    res = {"generated_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "subnets": {}}
    with Store(db, read_only=True) as store:
        for netuid in store.netuids():
            blocks = store.blocks(netuid)
            b100 = thinned(blocks)
            pre = run(store, netuid, b100, AlertEngine(preliminary=True))
            first_risky = sorted({a.block for a in pre.alerts if a.kind == "preliminary"})
            extra = set()
            for b in first_risky:
                i = bisect.bisect_left(blocks, b + 25)
                if i < len(blocks) and blocks[i] not in b100:
                    extra.add(blocks[i])
            seqs = {"A_every_25": blocks, "B_every_100": b100,
                    "C_100_plus_extra": sorted(set(b100) | extra)}
            sub = {"first_block": blocks[0], "last_block": blocks[-1],
                   "first_risky_readings_in_B": len(first_risky), "extra_readings": len(extra)}
            for name, seq in seqs.items():
                sub[name] = run(store, netuid, seq).summary()
                print(netuid, name, sub[name]["deregistrations_evaluated"],
                      sub[name]["recall"], sub[name]["median_lead_hours"],
                      sub[name]["warning_precision"], flush=True)
            res["subnets"][str(netuid)] = sub
    with open(out, "w") as f:
        json.dump(res, f, indent=1)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
