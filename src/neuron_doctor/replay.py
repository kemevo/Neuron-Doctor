"""Replay: run the live engine over recorded snapshots and score it.

The engine sees the snapshots one at a time, in order, with only the past
available to it, exactly as it would live. Real deregistrations in the data
are the ground truth for the evaluation:

- **warned:** a deregistered hotkey had a risk alert open before it was gone,
- **lead time:** how long before it was gone that alert opened,
- **unnecessary alerts:** risk alerts for hotkeys that were *not* evicted
  within ``horizon_hours`` afterwards, per hotkey-week observed.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable
from dataclasses import dataclass, field

from .alerts import Alert, AlertEngine, subnet_wide_problems
from .health import check
from .models import BLOCK_SECONDS, SubnetSnapshot
from .risk import eviction_order, immunity_left, registrations_per_day
from .timeline import deregistrations

RISK_CODES = {"EVICTION_RISK", "ZERO_INCENTIVE", "NO_VALIDATOR_WEIGHTS"}
HISTORY_WINDOW = 3 * 7200  # blocks of past data used for the registration rate


@dataclass
class ReplayResult:
    netuid: int
    snapshots: int
    first_block: int
    last_block: int
    alerts: list[Alert] = field(default_factory=list)
    evaluated_deregistrations: int = 0
    warned: int = 0
    lead_hours: list[float] = field(default_factory=list)
    unnecessary_alerts: int = 0
    hotkey_weeks: float = 0.0

    @property
    def recall(self) -> float | None:
        if not self.evaluated_deregistrations:
            return None
        return self.warned / self.evaluated_deregistrations

    @property
    def median_lead_hours(self) -> float | None:
        return statistics.median(self.lead_hours) if self.lead_hours else None

    @property
    def unnecessary_per_hotkey_week(self) -> float | None:
        if self.hotkey_weeks <= 0:
            return None
        return self.unnecessary_alerts / self.hotkey_weeks

    def summary(self) -> dict:
        return {
            "netuid": self.netuid,
            "snapshots": self.snapshots,
            "blocks": [self.first_block, self.last_block],
            "deregistrations_evaluated": self.evaluated_deregistrations,
            "warned_before_deregistration": self.warned,
            "recall": round(self.recall, 3) if self.recall is not None else None,
            "median_lead_hours": round(self.median_lead_hours, 1)
            if self.median_lead_hours is not None else None,
            "unnecessary_alerts": self.unnecessary_alerts,
            "unnecessary_per_hotkey_week": round(self.unnecessary_per_hotkey_week, 3)
            if self.unnecessary_per_hotkey_week is not None else None,
            "alerts_total": len(self.alerts),
        }


def replay(
    snapshots: Iterable[SubnetSnapshot],
    *,
    hotkeys: set[str] | None = None,
    engine: AlertEngine | None = None,
    horizon_hours: float = 48.0,
) -> ReplayResult:
    """Replay one subnet. ``hotkeys=None`` watches every neuron (evaluation mode)."""
    snaps = sorted(snapshots, key=lambda s: s.block)
    if not snaps:
        raise ValueError("no snapshots to replay")
    engine = engine or AlertEngine()
    result = ReplayResult(snaps[0].netuid, len(snaps), snaps[0].block, snaps[-1].block)
    history: list[SubnetSnapshot] = []
    watched_blocks: dict[str, int] = {}
    prev_block = None
    open_risk: dict[str, int] = {}  # hotkey -> block the first risk alert opened

    for snap in snaps:
        history.append(snap)
        while history and history[0].block < snap.block - HISTORY_WINDOW:
            history.pop(0)
        order = eviction_order(snap)
        rate = registrations_per_day(history)
        suppressed = subnet_wide_problems(snap)
        result.alerts.extend(engine.subnet_notice(snap, snap.collected_at))
        targets = {n.hotkey for n in snap.neurons} if hotkeys is None else hotkeys
        if hotkeys is None:  # evaluation mode: also follow hotkeys that just vanished
            targets |= {hk for hk in open_risk}
        for hk in sorted(targets):
            report = check(snap, hk, order=order, rate=rate, history=history[-2:])
            if report.role == "validator" and hotkeys is None:
                continue  # evaluation scores miner eviction warnings
            alerts = engine.evaluate(report, snap.collected_at, suppressed)
            for a in alerts:
                if a.kind == "open" and a.code in RISK_CODES:
                    open_risk.setdefault(hk, a.block)
            result.alerts.extend(alerts)
            if snap.by_hotkey(hk) is not None and prev_block is not None:
                watched_blocks[hk] = watched_blocks.get(hk, 0) + (snap.block - prev_block)
        if hotkeys is None:
            for hk in [h for h in open_risk if snap.by_hotkey(h) is None]:
                open_risk.pop(hk, None)
        prev_block = snap.block

    _score(result, snaps, hotkeys, horizon_hours, watched_blocks)
    return result


def _score(result, snaps, hotkeys, horizon_hours, watched_blocks) -> None:
    deregs = deregistrations(snaps)
    first_risk: dict[str, list[int]] = {}
    for a in result.alerts:
        if a.kind == "open" and a.code in RISK_CODES:
            first_risk.setdefault(a.hotkey, []).append(a.block)
    by_block = {s.block: s for s in snaps}
    gone: dict[str, int] = {}
    for d in deregs:
        if hotkeys is not None and d.hotkey not in hotkeys:
            continue
        last = by_block.get(d.last_seen_block)
        n = last.by_hotkey(d.hotkey) if last else None
        # Only evictions we could have seen coming: the hotkey was observed for
        # at least two snapshots and was past immunity when last seen.
        seen = sum(1 for s in snaps if s.block <= d.last_seen_block and s.by_hotkey(d.hotkey))
        if n is None or seen < 2 or immunity_left(n, last) > 0:
            continue
        result.evaluated_deregistrations += 1
        gone[d.hotkey] = d.gone_by_block
        before = [b for b in first_risk.get(d.hotkey, []) if b <= d.last_seen_block]
        if before:
            result.warned += 1
            result.lead_hours.append((d.gone_by_block - min(before)) * BLOCK_SECONDS / 3600)

    horizon = int(horizon_hours * 3600 / BLOCK_SECONDS)
    all_gone = {d.hotkey: d.gone_by_block for d in deregs}
    end = snaps[-1].block
    for hk, blocks in first_risk.items():
        for b in blocks:
            if b + horizon > end:
                continue  # not enough data after the alert to judge it
            g = all_gone.get(hk)
            if g is None or g > b + horizon:
                result.unnecessary_alerts += 1
    result.hotkey_weeks = sum(watched_blocks.values()) * BLOCK_SECONDS / (7 * 86400)
