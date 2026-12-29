"""Live monitoring of watched hotkeys: evaluate each new snapshot, send alerts.

On start the engine is primed with the last few recorded snapshots without
sending anything, so a restart does not repeat alerts that were already open.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from .alerts import Alert, AlertEngine, subnet_wide_problems
from .config import WatchTarget
from .health import check
from .models import BLOCK_SECONDS
from .notify import Notifier
from .rca import diagnose
from .risk import eviction_order
from .store import Store

log = logging.getLogger(__name__)

HISTORY_BLOCKS = 2 * 7200  # baseline window for root causes
SAMPLE_BLOCKS = 600  # one snapshot per ~2 h is enough for a baseline
PRIME_SNAPSHOTS = 6
DAILY_SECONDS = 86400


def format_alert(alert: Alert, target: WatchTarget | None, extra: list[str] = ()) -> str:
    icon = {"critical": "🔴", "warn": "🟠", "info": "🟢"}.get(alert.severity, "•")
    who = target.name if target else f"subnet {alert.netuid}"
    head = {
        "open": f"{icon} {who}: {alert.title}",
        "preliminary": f"🟡 {who}: early warning, not confirmed yet: {alert.title}",
        "escalate": f"{icon} {who}: now critical: {alert.title}",
        "close": f"{'🟠' if alert.severity == 'warn' else '🟢'} {who}: {alert.title}",
        "subnet_wide": f"🟠 subnet {alert.netuid}: {alert.title}",
        "rules_changed": f"⚙️ subnet {alert.netuid}: {alert.title}",
    }[alert.kind]
    lines = [head, f"netuid {alert.netuid} · block {alert.block} · {alert.code}"]
    if alert.evidence:
        ev = ", ".join(f"{k}={v}" for k, v in alert.evidence.items() if k != "block")
        if ev:
            lines.append(f"evidence: {ev}")
    lines.extend(extra)
    if alert.kind == "preliminary":
        lines.append("The next snapshot (about 20 minutes) confirms it or clears it.")
    if alert.suggestion:
        lines.append(f"next step: {alert.suggestion}")
    return "\n".join(lines)


class Monitor:
    def __init__(
        self,
        store: Store,
        targets: list[WatchTarget],
        notifier: Notifier,
        *,
        engine: AlertEngine | None = None,
        clock: Callable[[], float] = time.time,
        daily_report: bool = True,
    ):
        self.store = store
        self.targets = targets
        self.notifier = notifier
        self.engine = engine or AlertEngine()
        self._clock = clock
        self._last_block: dict[int, int] = {}
        self._daily = daily_report
        self._last_daily = clock()

    def _by_netuid(self) -> dict[int, list[WatchTarget]]:
        out: dict[int, list[WatchTarget]] = {}
        for t in self.targets:
            out.setdefault(t.netuid, []).append(t)
        return out

    def prime(self) -> None:
        """Feed recent history to the engine silently (no duplicate alerts after restart)."""
        for netuid, targets in self._by_netuid().items():
            latest = self.store.latest(netuid)
            if latest is None:
                continue
            blocks = self.store.blocks(netuid, latest.block - HISTORY_BLOCKS, latest.block)
            for block in blocks[-PRIME_SNAPSHOTS:]:
                self._evaluate(netuid, targets, block, send=False)

    def poll(self) -> list[Alert]:
        """Evaluate any snapshot newer than the last one seen. Returns alerts sent."""
        sent: list[Alert] = []
        for netuid, targets in self._by_netuid().items():
            latest = self.store.latest(netuid)
            if latest is None or latest.block <= self._last_block.get(netuid, -1):
                continue
            sent += self._evaluate(netuid, targets, latest.block, send=True)
        if self._daily and self._clock() - self._last_daily >= DAILY_SECONDS:
            self._last_daily = self._clock()
            report = self.daily_report()
            if report:
                self.notifier.send(report)
        return sent

    def _rule_changes(self, snap, targets) -> list[Alert]:
        """One notice when the subnet's watched settings differ from the snapshot before."""
        from .params import diff

        prev = self.store.latest(snap.netuid, at_or_before=snap.block - 1)
        found = diff(prev, snap) if prev is not None else []
        if not found:
            return []
        mine = sum(1 for t in targets if snap.by_hotkey(t.hotkey) is not None)
        return [Alert(
            "rules_changed", snap.netuid, "", "SUBNET_RULES_CHANGED", "warn", snap.block,
            snap.collected_at, "subnet settings changed",
            {c.key: f"{c.before} -> {c.after}" for c in found},
            "; ".join(c.impact for c in found if c.impact)
            + (f" {mine} watched neuron(s) on this subnet: check their place in line."
               if mine else ""),
        )]

    def _evaluate(self, netuid, targets, block, *, send: bool) -> list[Alert]:
        snap = self.store.load(netuid, block)
        if snap is None:
            return []
        self._last_block[netuid] = block
        history = self.store.sample(netuid, block - HISTORY_BLOCKS, block, SAMPLE_BLOCKS)
        order = eviction_order(snap)
        rate = self.store.registrations_per_day(netuid, block)
        alerts: list[tuple[Alert, WatchTarget | None]] = [
            (a, None) for a in self.engine.subnet_notice(snap, snap.collected_at)
        ]
        alerts.extend((a, None) for a in self._rule_changes(snap, targets))
        suppressed = subnet_wide_problems(snap) | self.engine.subnet_problems(netuid)
        for t in targets:
            report = check(snap, t.hotkey, role=t.role, order=order, rate=rate,
                           history=history[-2:])
            for a in self.engine.evaluate(report, snap.collected_at, suppressed):
                alerts.append((a, t))
        if not send:
            return []
        out = []
        for a, t in alerts:
            extra = []
            if a.kind in {"open", "escalate"} and t is not None and a.code != "NOT_REGISTERED":
                try:
                    d = diagnose(snap, t.hotkey, history, role=t.role)
                except Exception:  # noqa: BLE001 - the alert matters more than its RCA
                    log.exception("root-cause analysis failed for %s", t.name)
                else:
                    extra.append(d.headline)
                    for c in d.causes[:2]:
                        extra.append(f"likely cause ({c.confidence}): {c.title}")
            if self.notifier.send(format_alert(a, t, extra)):
                out.append(a)
        return out

    def daily_report(self) -> str:
        lines = ["📋 Neuron Doctor daily report"]
        for t in self.targets:
            snap = self.store.latest(t.netuid)
            if snap is None:
                lines.append(f"{t.name}: no data yet")
                continue
            start = snap.block - int(DAILY_SECONDS / BLOCK_SECONDS) * 2
            history = self.store.sample(t.netuid, start, snap.block, SAMPLE_BLOCKS)
            if snap.by_hotkey(t.hotkey) is None:
                # The same last-seen and gone-by blocks as the eviction alert.
                history = self.store.with_last_seen(t.netuid, t.hotkey, snap.block, history)
            d = diagnose(snap, t.hotkey, history, role=t.role)
            rank = d.health.metrics.get("eviction_rank")
            lines.append(
                f"{t.name}: {d.headline}"
                + (f", eviction rank {rank}" if rank is not None else "")
            )
        return "\n".join(lines) if self.targets else ""
