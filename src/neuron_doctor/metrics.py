"""Prometheus metrics, refreshed from the database after every collection cycle.

Gauges per watched hotkey (health score, eviction rank, ...) and per subnet
(registrations per day, median miner incentive, data freshness). A private
registry keeps tests independent and the endpoint free of process noise.
"""

from __future__ import annotations

import statistics

from .config import WatchTarget
from .health import check
from .models import BLOCK_SECONDS
from .rca import diagnose
from .risk import eviction_order, immunity_left
from .store import Store

HISTORY_BLOCKS = 2 * 7200  # baseline window for root causes
SAMPLE_BLOCKS = 600  # one snapshot per ~2 h is enough for a baseline
RAO = 1e9
LINE_LENGTH = 10  # neurons listed in the "next to be evicted" table per subnet
IMMUNITY_SOON_BLOCKS = 7200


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
        self.operational = g("operational_health",
                             "Health of the neuron itself 0-100, eviction line left out", hk)
        self.risk_level = g("eviction_risk_level",
                            "Eviction risk: 0 none/immune/low, 1 watch, 2 warn, 3 critical", hk)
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
        self.line = g(
            "eviction_line",
            "Next neurons to be evicted on each subnet (value = place in line)",
            ["netuid", "place", "uid", "hotkey", "emission_alpha", "registered_days_ago"],
        )
        self.immunity_soon = g(
            "immunity_ending",
            "Neurons whose immunity ends within a day (value = blocks left)",
            ["netuid", "uid", "hotkey", "hours_left"],
        )
        self.finding = g(
            "finding", "Active finding for a watched hotkey (value = 1)",
            ["netuid", "label", "code", "severity", "title"],
        )
        self.cause = g(
            "cause", "Likely root cause for a watched hotkey (value = pieces of evidence)",
            ["netuid", "label", "cause", "confidence", "fix"],
        )
        self.cycles = Counter("neuron_doctor_updates", "Metric refreshes", registry=self.registry)

    def update(self) -> None:
        for gauge in (self.line, self.immunity_soon, self.finding, self.cause):
            gauge.clear()
        for netuid in self.netuids:
            snap = self.store.latest(netuid)
            if snap is None:
                continue
            history = self.store.sample(
                netuid, snap.block - HISTORY_BLOCKS, snap.block, SAMPLE_BLOCKS
            )
            order = eviction_order(snap)
            rate = self.store.registrations_per_day(netuid, snap.block)
            miners = [n.incentive for n in snap.neurons if not n.validator_permit]
            self.regs.labels(netuid).set(rate)
            self.median.labels(netuid).set(statistics.median(miners) if miners else 0)
            self.uids.labels(netuid).set(snap.num_uids)
            self.max_uids.labels(netuid).set(snap.max_uids)
            self.block.labels(netuid).set(snap.block)
            self.age.labels(netuid).set(snap.collected_at)
            if snap.is_full:
                for place, n in enumerate(order[:LINE_LENGTH], start=1):
                    days = (snap.block - n.block_at_registration) * BLOCK_SECONDS / 86400
                    self.line.labels(
                        netuid, f"{place:02d}", n.uid, _short(n.hotkey),
                        f"{n.emission_rao / RAO:.4f}", f"{days:.1f}",
                    ).set(place)
            soon = sorted(
                (n for n in snap.neurons if 0 < immunity_left(n, snap) <= IMMUNITY_SOON_BLOCKS),
                key=lambda n: immunity_left(n, snap),
            )
            for n in soon[:LINE_LENGTH]:
                left = immunity_left(n, snap)
                self.immunity_soon.labels(
                    netuid, n.uid, _short(n.hotkey), f"{left * BLOCK_SECONDS / 3600:.1f}"
                ).set(left)
            for t in (t for t in self.targets if t.netuid == netuid):
                labels = (netuid, t.hotkey, t.name)
                report = check(snap, t.hotkey, role=t.role, order=order, rate=rate,
                               history=history[-2:])
                self.health.labels(*labels).set(report.score)
                self.operational.labels(*labels).set(report.operational_score)
                self.risk_level.labels(*labels).set(
                    {"watch": 1, "warn": 2, "critical": 3}.get(report.eviction_risk["level"], 0))
                for f in report.findings:
                    self.finding.labels(netuid, t.name, f.code, f.severity, f.title).set(1)
                if report.findings:
                    for c in diagnose(snap, t.hotkey, history, role=t.role).causes:
                        self.cause.labels(netuid, t.name, c.title, c.confidence, c.fix).set(
                            len(c.evidence)
                        )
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


def _short(hotkey: str) -> str:
    return f"{hotkey[:6]}…{hotkey[-4:]}" if len(hotkey) > 12 else hotkey
