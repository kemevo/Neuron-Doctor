"""Second root cause measurement (31 Dec 2026), with the 30 Dec chain halt kept apart.

Every drop is checked as rca_eval does (diagnosis from the past only, check on later
snapshots only). Groups:
  retrospective  drops at or before the v3 start block (rules were tuned on these),
  forward        drops after the v3 start block (26 Dec 14:28 UTC), never seen when
                 the rules were set,
  near_gap       forward drops whose later window reaches into the gap, or whose
                 24 h comparison window reaches back over it; reported apart.
Run: python -I rca_report.py <db> <rca-prospective/manifest.json> <out.json>
"""
import collections
import json
import sys
import time

from neuron_doctor import rca_eval
from neuron_doctor.rca import RCA_THRESHOLDS, RCA_VERSION
from neuron_doctor.store import Store

LATER = rca_eval._blocks(rca_eval.FUTURE_HOURS)
WINDOW = rca_eval._blocks(24.0)


def gaps(blocks):
    steps = [b - a for a, b in zip(blocks, blocks[1:], strict=False)]
    if not steps:
        return []
    typical = sorted(steps)[len(steps) // 2]
    return [(a, b) for a, b in zip(blocks, blocks[1:], strict=False) if b - a > 5 * typical]


def main(db, manifest_path, out):
    manifest = json.load(open(manifest_path))
    assert manifest["rca_version"] == RCA_VERSION and manifest["thresholds"] == RCA_THRESHOLDS
    groups = collections.defaultdict(list)
    info = {}
    with Store(db, read_only=True) as store:
        for netuid in store.netuids():
            start = manifest["start_blocks"].get(str(netuid))
            blocks = store.blocks(netuid)
            g = gaps(blocks)
            r = rca_eval.evaluate(store, netuid)
            info[netuid] = {"start_block": start, "gaps": g, "pending": r["pending"],
                            "skipped": r["skipped"]}
            print(netuid, len(r["events"]), "events", r["pending"], "pending", g, flush=True)
            for e in r["events"]:
                b = e["block"]
                if start is None or b <= start:
                    groups["retrospective"].append(e)
                    continue
                near = any(a - LATER <= b <= a or c <= b <= c + WINDOW for a, c in g)
                groups["near_gap" if near else "forward"].append(e)
    res = {"generated_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
           "rca_version": RCA_VERSION, "manifest": manifest, "subnets": info,
           "summary": {k: rca_eval.summarise(v) for k, v in groups.items()}}
    nc = collections.Counter((e["netuid"], e["block"]) for e in groups["retrospective"]
                             + groups["forward"] + groups["near_gap"]
                             if e["netuid"] == 61 and not e["answer"])
    res["sn61_no_cause_moments"] = nc.most_common(5)
    res["sn61_no_cause_top_codes"] = collections.Counter(
        e["top"] for e in groups["retrospective"] + groups["forward"] + groups["near_gap"]
        if e["netuid"] == 61 and not e["answer"]).most_common(6)
    res["events"] = {k: v for k, v in groups.items()}
    with open(out, "w") as f:
        json.dump(res, f, indent=1, default=str)
    for k, v in res["summary"].items():
        print(k, {x: v[x] for x in ("events", "named", "holds", "contradicted", "cannot_tell",
                                    "no_cause_named")})


if __name__ == "__main__":
    main(*sys.argv[1:4])
