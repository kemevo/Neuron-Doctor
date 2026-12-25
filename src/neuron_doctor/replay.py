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
from .audit import is_hotkey_swap
from .health import check
from .models import BLOCK_SECONDS, SubnetSnapshot
from .risk import BLOCKS_PER_DAY, eviction_order

WARNING_CODE = "EVICTION_RISK"
MATCH_KEYS = ("deregistrations_evaluated", "warned_before_deregistration", "recall",
              "median_lead_hours", "median_lead_hours_upper", "eviction_warnings_judged",
              "unnecessary_warnings", "warning_precision", "eviction_incidents_judged",
              "unnecessary_incidents", "incident_precision")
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
    # Summary of the same run with warnings matched by hotkey alone (the rule
    # before 24 Dec 2026), kept to show what matching per registration changed.
    matched_by_hotkey: dict | None = None
    # Evictions where the same hotkey registered again on the same UID between two
    # snapshots; found from the registration block since 24 Dec 2026.
    same_hotkey_reregistrations: int = 0
    # A new hotkey on the UID with the same coldkey and registration block: the
    # chain's hotkey swap. Not counted as a deregistration since 25 Dec 2026.
    hotkey_swaps: int = 0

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
            "same_hotkey_reregistrations": self.same_hotkey_reregistrations,
            "hotkey_swaps": self.hotkey_swaps,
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
            **({"matched_by_hotkey": {k: self.matched_by_hotkey[k] for k in MATCH_KEYS}}
               if self.matched_by_hotkey else {}),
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


@dataclass
class Evicted:
    """A registration that ended between two snapshots."""

    life: tuple[str, int]  # (hotkey, block_at_registration)
    uid: int
    last_seen: int  # block of the last snapshot that had it
    gone_by: int  # block of the first snapshot without it
    immunity_left: int  # blocks of immunity it had left when last seen
    same_hotkey: bool  # the same hotkey registered again on the same UID


@dataclass
class Checked:
    hotkey: str
    life: tuple[str, int]  # (hotkey, -1) when not registered
    report: object
    alerts: list[Alert]


class Stepper:
    """One subnet's snapshots through the live alert engine, one at a time.

    Only the past is visible at each step, exactly as live. ``replay`` scores a
    recording with it; ``prospective`` logs its alerts as they happen.
    """

    def __init__(self, engine: AlertEngine | None = None, hotkeys: set[str] | None = None):
        self.engine = engine or AlertEngine()
        self.hotkeys = hotkeys
        self.window: deque = deque()
        self.recent: deque = deque(maxlen=2)
        self.prev: SubnetSnapshot | None = None
        self.hotkey_swaps = 0  # UIDs taken over by the chain's hotkey swap, not evictions

    def step(self, snap: SubnetSnapshot) -> tuple[list[Evicted], list[Checked], list[Alert]]:
        if self.prev is not None and snap.block <= self.prev.block:
            raise ValueError("snapshots must be in increasing block order")
        prev = self.prev
        self.window.append((snap.block,
                            {(n.uid, n.block_at_registration) for n in snap.neurons}))
        while self.window and self.window[0][0] < snap.block - HISTORY_WINDOW:
            self.window.popleft()
        self.recent.append(snap)

        evicted: list[Evicted] = []
        if prev is not None:
            before = {n.uid: n for n in prev.neurons}
            for n in snap.neurons:
                old = before.get(n.uid)
                # Evicted: the UID has a new hotkey, or the same hotkey registered
                # again on it between the two snapshots (a new registration block).
                if old is not None and (old.hotkey != n.hotkey
                                        or old.block_at_registration != n.block_at_registration):
                    if is_hotkey_swap(old, n):
                        self.hotkey_swaps += 1
                        continue  # the chain's hotkey swap, not an eviction
                    evicted.append(Evicted(
                        (old.hotkey, old.block_at_registration), n.uid, prev.block, snap.block,
                        prev.immunity_period - (prev.block - old.block_at_registration),
                        old.hotkey == n.hotkey))

        engine = self.engine
        order = eviction_order(snap)
        rate = _rate(self.window, snap.block)
        notices = engine.subnet_notice(snap, snap.collected_at)
        suppressed = subnet_wide_problems(snap) | engine.subnet_problems(snap.netuid)
        if self.hotkeys is None:
            targets = {n.hotkey for n in snap.neurons} | {e.life[0] for e in evicted}
        else:
            targets = set(self.hotkeys)
        checked: list[Checked] = []
        for hk in sorted(targets):
            report = check(snap, hk, order=order, rate=rate, history=list(self.recent))
            if report.role == "validator" and self.hotkeys is None:
                continue  # evaluation scores miner eviction warnings
            me = snap.by_hotkey(hk)
            life = (hk, me.block_at_registration) if me is not None else (hk, -1)
            checked.append(Checked(hk, life, report,
                                   list(engine.evaluate(report, snap.collected_at, suppressed))))
        self.prev = snap
        return evicted, checked, notices


def replay(
    snapshots: Iterable[SubnetSnapshot],
    *,
    hotkeys: set[str] | None = None,
    engine: AlertEngine | None = None,
    horizon_hours: float = 48.0,
) -> ReplayResult:
    """Replay one subnet (snapshots in block order). ``hotkeys=None`` watches every miner."""
    stepper = Stepper(engine, hotkeys)
    horizon = int(horizon_hours * 3600 / BLOCK_SECONDS)
    result: ReplayResult | None = None
    prev: SubnetSnapshot | None = None
    watched_blocks: dict[str, int] = {}
    # Everything below is kept per registration, (hotkey, block_at_registration):
    # a hotkey that is evicted and registers again starts a new life, and a
    # warning from the earlier life must not count for the later eviction.
    seen_count: dict[tuple[str, int], int] = {}
    seen_by_hotkey: dict[str, int] = {}  # the old, per-hotkey count, for the comparison
    warnings: dict[tuple[str, int], list[int]] = {}  # blocks where an eviction warning opened
    incidents: dict[tuple[str, int], list[int]] = {}  # blocks where a warning incident opened
    # registration, last seen, gone by, reason excluded (None: scored), old-rule reason
    deregs: list[tuple[tuple[str, int], int, int, str | None, str | None]] = []
    immunity_end: set[tuple[tuple[str, int], int]] = set()  # scored, immunity ran out between

    for snap in snapshots:
        if result is None:
            result = ReplayResult(snap.netuid, first_block=snap.block,
                                  horizon_hours=horizon_hours)
        result.snapshots += 1
        result.last_block = snap.block
        evicted, checked, notices = stepper.step(snap)

        for e in evicted:
            # Scored: seen for at least two snapshots in this registration, and past
            # immunity when last seen, or with immunity running out before the next
            # snapshot (the tool warns ahead of that too).
            immune = e.immunity_left > e.gone_by - e.last_seen
            why = ("seen_in_fewer_than_two_snapshots" if seen_count.get(e.life, 0) < 2
                   else "still_immune_after_the_next_snapshot" if immune else None)
            old_why = ("seen_in_fewer_than_two_snapshots"
                       if seen_by_hotkey.get(e.life[0], 0) < 2
                       else "still_immune_after_the_next_snapshot" if immune else None)
            if why is None and e.immunity_left > 0:
                immunity_end.add((e.life, e.last_seen))
            deregs.append((e.life, e.last_seen, e.gone_by, why, old_why))
            if e.same_hotkey:
                result.same_hotkey_reregistrations += 1
        for n in snap.neurons:
            life = (n.hotkey, n.block_at_registration)
            seen_count[life] = seen_count.get(life, 0) + 1
            seen_by_hotkey[n.hotkey] = seen_by_hotkey.get(n.hotkey, 0) + 1

        result.alerts.extend(notices)
        for c in checked:
            for a in c.alerts:
                result.alerts.append(a)
                if a.kind in {"open", "escalate"} and a.code == WARNING_CODE:
                    warnings.setdefault(c.life, []).append(a.block)
                if a.kind == "open" and a.code == WARNING_CODE:
                    incidents.setdefault(c.life, []).append(a.block)
            if c.life[1] != -1 and prev is not None:
                gap = snap.block - prev.block
                watched_blocks[c.hotkey] = watched_blocks.get(c.hotkey, 0) + gap
        prev = snap

    if result is None:
        raise ValueError("no snapshots to replay")

    _score(result, deregs, warnings, incidents, immunity_end, horizon, hotkeys)
    # The same alerts matched the old way, by hotkey alone, so the change can be shown.
    by_hotkey: dict = {}
    for (hk, _), blocks in warnings.items():
        by_hotkey.setdefault((hk, 0), []).extend(blocks)
    inc_by_hotkey: dict = {}
    for (hk, _), blocks in incidents.items():
        inc_by_hotkey.setdefault((hk, 0), []).extend(blocks)
    old = ReplayResult(result.netuid, last_block=result.last_block, horizon_hours=horizon_hours)
    _score(old, [((life[0], 0), ls, g, ow, ow) for life, ls, g, _, ow in deregs],
           {k: sorted(v) for k, v in by_hotkey.items()},
           {k: sorted(v) for k, v in inc_by_hotkey.items()},
           {((life[0], 0), b) for life, b in immunity_end}, horizon, hotkeys)
    result.matched_by_hotkey = old.summary()
    result.hotkey_weeks = sum(watched_blocks.values()) * BLOCK_SECONDS / (7 * 86400)
    result.hotkey_swaps = stepper.hotkey_swaps
    return result


def _score(result: ReplayResult, deregs, warnings, incidents, immunity_end, horizon, hotkeys):
    for life, last_seen, gone_by, why, _ in deregs:
        if hotkeys is not None and life[0] not in hotkeys:
            continue
        result.observed_deregistrations += 1
        if why is not None:
            result.excluded[why] = result.excluded.get(why, 0) + 1
            continue
        result.evaluated_deregistrations += 1
        at_immunity_end = (life, last_seen) in immunity_end
        if at_immunity_end:
            result.evaluated_at_immunity_end += 1
        before = [b for b in warnings.get(life, []) if gone_by - horizon <= b <= last_seen]
        if before:
            result.warned += 1
            if at_immunity_end:
                result.warned_at_immunity_end += 1
            first = min(before)
            result.lead_hours.append((last_seen - first) * BLOCK_SECONDS / 3600)
            result.lead_hours_upper.append((gone_by - first) * BLOCK_SECONDS / 3600)

    gone_at: dict = {}
    for life, _, g, _, _ in deregs:
        gone_at.setdefault(life, []).append(g)
    for life, blocks in warnings.items():
        for b in blocks:
            if b + horizon > result.last_block:
                continue  # not enough data after the warning to judge it
            result.judged_warnings += 1
            if not any(b <= g <= b + horizon for g in gone_at.get(life, [])):
                result.unnecessary_alerts += 1
    for life, blocks in incidents.items():
        for b in blocks:
            if b + horizon > result.last_block:
                continue
            result.judged_incidents += 1
            if not any(b <= g <= b + horizon for g in gone_at.get(life, [])):
                result.unnecessary_incidents += 1


def _old_totals(summaries: list[dict]) -> dict | None:
    """Totals with warnings matched by hotkey alone, the rule used before 24 Dec 2026."""
    old = [s["matched_by_hotkey"] for s in summaries if s.get("matched_by_hotkey")]
    if not old or len(old) != len(summaries):
        return None
    scored = sum(o["deregistrations_evaluated"] for o in old)
    warned = sum(o["warned_before_deregistration"] for o in old)
    return {
        "scored": scored,
        "warned": warned,
        "recall": warned / scored if scored else None,
        "precision_alerts": _ratio(old, "eviction_warnings_judged", "unnecessary_warnings"),
        "precision_incidents": _ratio(old, "eviction_incidents_judged",
                                      "unnecessary_incidents"),
    }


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
        "matched_by_hotkey": _old_totals(summaries),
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
            "Every count is per registration: a hotkey that is deregistered and registers "
            "again starts a new life, and a warning from the earlier life does not count for "
            "a later eviction. Until 24 December 2026 warnings were matched by hotkey alone; "
            "matched_by_hotkey gives the same run counted that way.",
            "The time estimate uses the last three days' registration rate; registrations "
            "come in bursts, so a neuron can go sooner or later than estimated.",
        ],
    }
