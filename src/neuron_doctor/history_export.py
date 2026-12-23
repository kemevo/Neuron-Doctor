"""Export recorded snapshots as OpenMetrics, so Prometheus can show history.

Prometheus only sees values from the moment it starts scraping. This writes
the same gauges the live exporter publishes, one sample per recorded snapshot,
with the snapshot's own timestamp, for ``promtool tsdb create-blocks-from
openmetrics``. Only the gauges that make sense per snapshot are exported.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Iterable
from typing import TextIO

from .config import WatchTarget
from .health import check
from .risk import eviction_order, registrations_per_day
from .store import Store

HISTORY_BLOCKS = 3 * 7200
RAO = 1e9

_HELP = {
    "subnet_registrations_per_day": "Observed registrations per day",
    "subnet_miner_median_incentive": "Median miner incentive",
    "subnet_uids": "Registered UIDs",
    "subnet_max_uids": "UID capacity",
    "last_snapshot_block": "Block of the newest snapshot",
    "health_score": "Heuristic health score 0-100",
    "eviction_rank": "Place in the eviction line (1 = next); -1 if immune",
    "immunity_blocks_left": "Blocks of immunity left",
    "incentive": "Incentive (0-1)",
    "emission_alpha": "Emission per epoch in alpha",
    "validators_weighting": "Permitted validators weighting the hotkey",
    "vtrust": "Validator trust (0-1)",
    "blocks_since_weights": "Blocks since the validator last set weights",
    "registered": "1 if the hotkey is registered",
}


def _labels(d: dict) -> str:
    inner = ",".join(f'{k}="{v}"' for k, v in sorted(d.items()))
    return "{" + inner + "}"


def collect_samples(
    store: Store,
    netuids: Iterable[int],
    targets: list[WatchTarget],
    *,
    since: float | None = None,
    until: float | None = None,
) -> dict[str, dict[str, list[tuple[float, float]]]]:
    """{metric: {label-string: [(timestamp, value), ...]}}"""
    out: dict[str, dict[str, list[tuple[float, float]]]] = defaultdict(lambda: defaultdict(list))
    for netuid in sorted(set(netuids) | {t.netuid for t in targets}):
        history: list = []
        for snap in store.iter_snapshots(netuid):
            history.append(snap)
            while history and history[0].block < snap.block - HISTORY_BLOCKS:
                history.pop(0)
            ts = snap.collected_at
            if (since is not None and ts < since) or (until is not None and ts >= until):
                continue
            sn = _labels({"netuid": netuid})
            miners = [n.incentive for n in snap.neurons if not n.validator_permit]
            rate = registrations_per_day(history)
            out["subnet_registrations_per_day"][sn].append((ts, rate))
            out["subnet_miner_median_incentive"][sn].append(
                (ts, statistics.median(miners) if miners else 0.0)
            )
            out["subnet_uids"][sn].append((ts, snap.num_uids))
            out["subnet_max_uids"][sn].append((ts, snap.max_uids))
            out["last_snapshot_block"][sn].append((ts, snap.block))
            mine = [t for t in targets if t.netuid == netuid]
            if not mine:
                continue
            order = eviction_order(snap)
            for t in mine:
                hk = _labels({"netuid": netuid, "hotkey": t.hotkey, "label": t.name})
                report = check(snap, t.hotkey, role=t.role, order=order, rate=rate,
                               history=history[-2:])
                out["health_score"][hk].append((ts, report.score))
                n = snap.by_hotkey(t.hotkey)
                out["registered"][hk].append((ts, 1 if n else 0))
                if n is None:
                    continue
                m = report.metrics
                rank = m.get("eviction_rank")
                out["eviction_rank"][hk].append((ts, rank if rank is not None else -1))
                out["immunity_blocks_left"][hk].append((ts, m["immunity_blocks_left"]))
                out["incentive"][hk].append((ts, n.incentive))
                out["emission_alpha"][hk].append((ts, n.emission_rao / RAO))
                if n.w_in_count is not None:
                    out["validators_weighting"][hk].append((ts, n.w_in_count))
                if n.vtrust is not None:
                    out["vtrust"][hk].append((ts, n.vtrust))
                if "blocks_since_weights" in m:
                    out["blocks_since_weights"][hk].append((ts, m["blocks_since_weights"]))
    return out


def write_openmetrics(samples: dict, fh: TextIO) -> int:
    count = 0
    for metric in sorted(samples):
        name = f"neuron_doctor_{metric}"
        fh.write(f"# HELP {name} {_HELP.get(metric, metric)}\n# TYPE {name} gauge\n")
        for labels in sorted(samples[metric]):
            for ts, value in sorted(samples[metric][labels]):
                fh.write(f"{name}{labels} {float(value)} {ts:.3f}\n")
                count += 1
    fh.write("# EOF\n")
    return count
