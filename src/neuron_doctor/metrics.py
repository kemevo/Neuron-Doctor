"""Prometheus metrics, refreshed from the database after every collection cycle.

Gauges per watched hotkey (health score, eviction rank, ...) and per subnet
(registrations per day, median miner incentive, data freshness). A private
registry keeps tests independent and the endpoint free of process noise.
"""

from __future__ import annotations

import statistics

from .config import WatchTarget
from .health import check
from .risk import eviction_order, registrations_per_day
from .store import Store

HISTORY_BLOCKS = 3 * 7200
RAO = 1e9


class MetricsExporter:
    def __init__(self, store: Store, targets: list[WatchTarget], netuids: list[int]):
        from prometheus_client import CollectorRegistry, Counter, Gauge  # noqa: PLC0415

        self.store = store
        self.targets = targets
        self.netuids = sorted(set(netuids) | {t.netuid for t in targets})
        self.registry = CollectorRegistry()
        hk = ["netuid", "hotkey", "label"]
        sn = ["netuid"]

        def g(name: str, doc: str, labels: list[str]) -> Gauge:
            return Gauge(f"neuron_doctor_{name}", doc, labels, registry=self.registry)

        self.health = g("health_score", "Heuristic health score 0-100", hk)
        self.findings = g("findings", "Number of findings by severity", [*hk, "severity"])
        self.rank = g("eviction_rank", "Place in the eviction line (1 = next); -1 if immune", hk)
        self.immunity = g("immunity_blocks_left", "Blocks of immunity left", hk)
        self.incentive = g("incentive", "Incentive (0-1)", hk)
        self.emission = g("emission_alpha", "Emission per epoch in alpha", hk)
        self.weighting = g("validators_weighting", "Permitted validators weighting the hotkey", hk)
        self.vtrust = g("vtrust", "Validator trust (0-1)", hk)
        self.since = g("blocks_since_weights", "Blocks since the validator last set weights", hk)
        self.registered = g("registered", "1 if the hotkey is registered", hk)
        self.regs = g("subnet_registrations_per_day", "Observed registrations per day", sn)
        self.median = g("subnet_miner_median_incentive", "Median miner incentive", sn)
        self.uids = g("subnet_uids", "Registered UIDs", sn)
        self.max_uids = g("subnet_max_uids", "UID capacity", sn)
        self.block = g("last_snapshot_block", "Block of the newest snapshot", sn)
        self.age = g("last_snapshot_timestamp", "Unix time of the newest snapshot", sn)
        self.cycles = Counter("neuron_doctor_updates", "Metric refreshes", registry=self.registry)

    def update(self) -> None:
        for netuid in self.netuids:
            snap = self.store.latest(netuid)
            if snap is None:
                continue
            history = list(
                self.store.iter_snapshots(netuid, snap.block - HISTORY_BLOCKS, snap.block)
            )
            order = eviction_order(snap)
            rate = registrations_per_day(history)
            miners = [n.incentive for n in snap.neurons if not n.validator_permit]
            self.regs.labels(netuid).set(rate)
            self.median.labels(netuid).set(statistics.median(miners) if miners else 0)
            self.uids.labels(netuid).set(snap.num_uids)
            self.max_uids.labels(netuid).set(snap.max_uids)
            self.block.labels(netuid).set(snap.block)
            self.age.labels(netuid).set(snap.collected_at)
            for t in (t for t in self.targets if t.netuid == netuid):
                labels = (netuid, t.hotkey, t.name)
                report = check(snap, t.hotkey, role=t.role, order=order, rate=rate,
                               history=history[-2:])
                self.health.labels(*labels).set(report.score)
                for sev in ("critical", "warn", "info"):
                    self.findings.labels(*labels, sev).set(
                        sum(1 for f in report.findings if f.severity == sev)
                    )
                n = snap.by_hotkey(t.hotkey)
                self.registered.labels(*labels).set(1 if n else 0)
                if n is None:
                    continue
                m = report.metrics
                self.rank.labels(*labels).set(
                    m["eviction_rank"] if m.get("eviction_rank") is not None else -1
                )
                self.immunity.labels(*labels).set(m["immunity_blocks_left"])
                self.incentive.labels(*labels).set(n.incentive)
                self.emission.labels(*labels).set(n.emission_rao / RAO)
                if n.w_in_count is not None:
                    self.weighting.labels(*labels).set(n.w_in_count)
                if n.vtrust is not None:
                    self.vtrust.labels(*labels).set(n.vtrust)
                if "blocks_since_weights" in m:
                    self.since.labels(*labels).set(m["blocks_since_weights"])
        self.cycles.inc()

    def serve(self, port: int, addr: str = "0.0.0.0") -> None:
        from prometheus_client import start_http_server  # noqa: PLC0415

        start_http_server(port, addr=addr, registry=self.registry)
