"""Replay: run the live engine over recorded snapshots and score it.

The engine sees the snapshots one at a time, in order, with only the past
available to it, exactly as it would live. Real deregistrations in the data
are the ground truth. The score is about eviction warnings (EVICTION_RISK):

- **warned:** an eviction warning opened within ``horizon_hours`` before the
  hotkey was gone (an older warning about an earlier incident does not count),
- **lead time:** how long before it was gone that warning opened,
- **unnecessary warnings:** eviction warnings for hotkeys that were *not*
  evicted within ``horizon_hours`` afterwards, per hotkey-week observed.

Snapshots are streamed: only the last two are kept whole, so two weeks of a
256-UID subnet replay in little memory.
"""

from __future__ import annotations

import statistics
from collections import Counter, deque
from collections.abc import Iterable
from dataclasses import dataclass, field

from .alerts import Alert, AlertEngine, subnet_wide_problems
from .health import check
from .models import BLOCK_SECONDS, SubnetSnapshot
from .risk import BLOCKS_PER_DAY, eviction_order

WARNING_CODE = "EVICTION_RISK"
HISTORY_WINDOW = 3 * 7200  # blocks of past data used for the registration rate


@dataclass
class ReplayResult:
    netuid: int
    snapshots: int = 0
    first_block: int = 0
    last_block: int = 0
    horizon_hours: float = 48.0
    alerts: list[Alert] = field(default_factory=list)
    observed_deregistrations: int = 0
    excluded: dict[str, int] = field(default_factory=dict)
    evaluated_deregistrations: int = 0
    warned: int = 0
    # Of those, the ones whose immunity ran out between the last two snapshots.
    evaluated_at_immunity_end: int = 0
    warned_at_immunity_end: int = 0
    # Lead time is bounded by the snapshot interval: the hotkey went some time
    # between its last snapshot and the next. ``lead_hours`` measures to the
    # last snapshot that still had it (a lower bound), ``lead_hours_upper`` to
    # the first one without it.
    lead_hours: list[float] = field(default_factory=list)
    lead_hours_upper: list[float] = field(default_factory=list)
    unnecessary_alerts: int = 0
    judged_warnings: int = 0
    # The same, counting each warning incident once: an opened warning and its
    # escalation to critical are one incident, not two alerts.
    unnecessary_incidents: int = 0
    judged_incidents: int = 0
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
    def median_lead_hours_upper(self) -> float | None:
        return statistics.median(self.lead_hours_upper) if self.lead_hours_upper else None

    @property
    def unnecessary_per_hotkey_week(self) -> float | None:
        if self.hotkey_weeks <= 0:
            return None
        return self.unnecessary_alerts / self.hotkey_weeks

    @property
    def incident_precision(self) -> float | None:
        if not self.judged_incidents:
            return None
        return 1 - self.unnecessary_incidents / self.judged_incidents

    @property
    def precision(self) -> float | None:
        if not self.judged_warnings:
            return None
        return 1 - self.unnecessary_alerts / self.judged_warnings

    def summary(self) -> dict:
        opened = Counter(a.code for a in self.alerts if a.kind == "open")

        def r(v, n=3):
            return round(v, n) if v is not None else None

        return {
            "netuid": self.netuid,
            "snapshots": self.snapshots,
            "blocks": [self.first_block, self.last_block],
            "horizon_hours": self.horizon_hours,
            "deregistrations_observed": self.observed_deregistrations,
            "deregistrations_excluded": dict(sorted(self.excluded.items())),
            "deregistrations_evaluated": self.evaluated_deregistrations,
            "warned_before_deregistration": self.warned,
            "recall": r(self.recall),
            "evaluated_at_immunity_end": self.evaluated_at_immunity_end,
            "recall_at_immunity_end": r(self.warned_at_immunity_end
                                        / self.evaluated_at_immunity_end
                                        if self.evaluated_at_immunity_end else None),
            "recall_past_immunity": r(
                (self.warned - self.warned_at_immunity_end)
                / (self.evaluated_deregistrations - self.evaluated_at_immunity_end)
                if self.evaluated_deregistrations > self.evaluated_at_immunity_end else None),
            "median_lead_hours": r(self.median_lead_hours, 1),
            "median_lead_hours_upper": r(self.median_lead_hours_upper, 1),
            "eviction_warnings_judged": self.judged_warnings,
            "unnecessary_warnings": self.unnecessary_alerts,
            "warning_precision": r(self.precision),
            "eviction_incidents_judged": self.judged_incidents,
            "unnecessary_incidents": self.unnecessary_incidents,
            "incident_precision": r(self.incident_precision),
            "unnecessary_per_hotkey_week": r(self.unnecessary_per_hotkey_week),
            "alerts_opened_by_code": dict(sorted(opened.items())),
        }


def _rate(window: deque, head: int) -> float:
    """registrations_per_day over a window of (block, {(uid, reg_block)}) entries."""
    if not window:
        return 0.0
    span = int(3 * BLOCKS_PER_DAY)
    start = max(head - span, window[0][0])
    if start >= head:
        start = head - span
    seen: set = set()
    for block, pairs in window:
        if block >= start:
            seen.update(p for p in pairs if start < p[1] <= head)
    return len(seen) * BLOCKS_PER_DAY / (head - start)


def replay(
    snapshots: Iterable[SubnetSnapshot],
    *,
    hotkeys: set[str] | None = None,
    engine: AlertEngine | None = None,
    horizon_hours: float = 48.0,
) -> ReplayResult:
    """Replay one subnet (snapshots in block order). ``hotkeys=None`` watches every miner."""
    engine = engine or AlertEngine()
    horizon = int(horizon_hours * 3600 / BLOCK_SECONDS)
    result: ReplayResult | None = None
    window: deque = deque()
    recent: deque = deque(maxlen=2)
    prev: SubnetSnapshot | None = None
    watched_blocks: dict[str, int] = {}
    seen_count: dict[str, int] = {}
    warnings: dict[str, list[int]] = {}  # hotkey -> blocks where an eviction warning opened
    incidents: dict[str, list[int]] = {}  # hotkey -> blocks where a warning incident opened
    # hotkey, last seen, gone by, reason it is excluded from scoring (None: scored)
    deregs: list[tuple[str, int, int, str | None]] = []
    immunity_end: set[tuple[str, int]] = set()  # scored ones whose immunity ran out between

    for snap in snapshots:
        if result is None:
            result = ReplayResult(snap.netuid, first_block=snap.block,
                                  horizon_hours=horizon_hours)
        elif snap.block <= result.last_block:
            raise ValueError("snapshots must be in increasing block order")
        result.snapshots += 1
        result.last_block = snap.block

        window.append((snap.block, {(n.uid, n.block_at_registration) for n in snap.neurons}))
        while window and window[0][0] < snap.block - HISTORY_WINDOW:
            window.popleft()
        recent.append(snap)

        gone_now: set[str] = set()
        if prev is not None:
            before = {n.uid: n for n in prev.neurons}
            for n in snap.neurons:
                old = before.get(n.uid)
                if old is not None and old.hotkey != n.hotkey:
                    left = prev.immunity_period - (prev.block - old.block_at_registration)
                    # Only evictions we could have seen coming: observed for at
                    # least two snapshots and past immunity when last seen.
                    # Scored: past immunity when last seen, or immunity that ran out
                    # before the next snapshot (the tool warns ahead of that too).
                    if seen_count.get(old.hotkey, 0) < 2:
                        why = "seen_in_fewer_than_two_snapshots"
                    elif left > snap.block - prev.block:
                        why = "still_immune_after_the_next_snapshot"
                    else:
                        why = None
                    if why is None and left > 0:
                        immunity_end.add((old.hotkey, prev.block))
                    deregs.append((old.hotkey, prev.block, snap.block, why))
                    gone_now.add(old.hotkey)
        for n in snap.neurons:
            seen_count[n.hotkey] = seen_count.get(n.hotkey, 0) + 1

        order = eviction_order(snap)
        rate = _rate(window, snap.block)
        result.alerts.extend(engine.subnet_notice(snap, snap.collected_at))
        suppressed = subnet_wide_problems(snap) | engine.subnet_problems(snap.netuid)
        if hotkeys is None:
            targets = {n.hotkey for n in snap.neurons} | gone_now
        else:
            targets = set(hotkeys)
        for hk in sorted(targets):
            report = check(snap, hk, order=order, rate=rate, history=list(recent))
            if report.role == "validator" and hotkeys is None:
                continue  # evaluation scores miner eviction warnings
            for a in engine.evaluate(report, snap.collected_at, suppressed):
                result.alerts.append(a)
                if a.kind in {"open", "escalate"} and a.code == WARNING_CODE:
                    warnings.setdefault(hk, []).append(a.block)
                if a.kind == "open" and a.code == WARNING_CODE:
                    incidents.setdefault(hk, []).append(a.block)
            if snap.by_hotkey(hk) is not None and prev is not None:
                watched_blocks[hk] = watched_blocks.get(hk, 0) + (snap.block - prev.block)
        prev = snap

    if result is None:
        raise ValueError("no snapshots to replay")

    for hk, last_seen, gone_by, why in deregs:
        if hotkeys is not None and hk not in hotkeys:
            continue
        result.observed_deregistrations += 1
        if why is not None:
            result.excluded[why] = result.excluded.get(why, 0) + 1
            continue
        result.evaluated_deregistrations += 1
        at_immunity_end = (hk, last_seen) in immunity_end
        if at_immunity_end:
            result.evaluated_at_immunity_end += 1
        before = [b for b in warnings.get(hk, []) if gone_by - horizon <= b <= last_seen]
        if before:
            result.warned += 1
            if at_immunity_end:
                result.warned_at_immunity_end += 1
            first = min(before)
            result.lead_hours.append((last_seen - first) * BLOCK_SECONDS / 3600)
            result.lead_hours_upper.append((gone_by - first) * BLOCK_SECONDS / 3600)

    gone_at: dict[str, list[int]] = {}
    for hk, _, g, _ in deregs:
        gone_at.setdefault(hk, []).append(g)
    for hk, blocks in warnings.items():
        for b in blocks:
            if b + horizon > result.last_block:
                continue  # not enough data after the warning to judge it
            result.judged_warnings += 1
            if not any(b <= g <= b + horizon for g in gone_at.get(hk, [])):
                result.unnecessary_alerts += 1
    for hk, blocks in incidents.items():
        for b in blocks:
            if b + horizon > result.last_block:
                continue
            result.judged_incidents += 1
            if not any(b <= g <= b + horizon for g in gone_at.get(hk, [])):
                result.unnecessary_incidents += 1
    result.hotkey_weeks = sum(watched_blocks.values()) * BLOCK_SECONDS / (7 * 86400)
    return result


def _ratio(summaries: list[dict], judged: str, bad: str) -> float | None:
    j = sum(s.get(judged) or 0 for s in summaries)
    return (j - sum(s.get(bad) or 0 for s in summaries)) / j if j else None


def accuracy_report(summaries: list[dict]) -> dict:
    """Totals over per-subnet replay summaries, for publishing (web accuracy page)."""
    import datetime as _dt

    observed = sum(s["deregistrations_observed"] for s in summaries)
    scored = sum(s["deregistrations_evaluated"] for s in summaries)
    warned = sum(s["warned_before_deregistration"] for s in summaries)
    unneeded = [s["unnecessary_per_hotkey_week"] for s in summaries
                if s["unnecessary_per_hotkey_week"] is not None]
    first = min((s["blocks"][0] for s in summaries), default=None)
    last = max((s["blocks"][1] for s in summaries), default=None)
    return {
        "generated_at": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "window": f"blocks {first}-{last}" if first is not None else "",
        "totals": {
            "observed": observed,
            "scored": scored,
            "warned": warned,
            "recall": warned / scored if scored else None,
            "unnecessary_per_hotkey_week_max": max(unneeded, default=0.0),
            "precision_alerts": _ratio(summaries, "eviction_warnings_judged",
                                       "unnecessary_warnings"),
            "precision_incidents": _ratio(summaries, "eviction_incidents_judged",
                                          "unnecessary_incidents"),
        },
        "subnets": summaries,
        "method": [
            "A deregistration is a UID whose hotkey changed between two snapshots, about "
            "20 minutes apart.",
            "Scored: seen in at least two snapshots, and past immunity when last seen or "
            "with immunity running out before the next snapshot. The rest are counted as "
            "excluded, with the reason.",
            "Recall: scored deregistrations with an eviction warning open within the 48 "
            "hours before.",
            "Lead time is a range: from the first warning to the last snapshot that still "
            "had the hotkey, and to the first one without it.",
            "Unneeded: an eviction warning whose hotkey was still registered 48 hours later, "
            "per hotkey-week watched.",
            "Precision is given two ways. Per alert: every eviction warning sent, an "
            "escalation to critical counted as its own alert. Per incident: each warning "
            "counted once from when it opens, escalation included. Either is right when the "
            "hotkey was deregistered within 48 hours. A hotkey that registers again later is "
            "a new incident.",
            "The time estimate uses the last three days' registration rate; registrations "
            "come in bursts, so a neuron can go sooner or later than estimated.",
        ],
    }
