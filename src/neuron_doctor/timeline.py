"""Incident timeline: what happened to a hotkey, in order, from recorded snapshots.

Events are derived only from consecutive snapshots, so the timeline of a
replayed database is exactly the timeline the live tool would have shown.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from .models import SubnetSnapshot
from .risk import eviction_order

DROP_RATIO = 0.5  # incentive below half of its own recent baseline
RECOVER_RATIO = 0.8  # back above 80% of the baseline closes the drop
BASELINE_SNAPSHOTS = 6
DANGER_RANK = 3


@dataclass
class Event:
    block: int
    at: float
    kind: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class Deregistration:
    uid: int
    hotkey: str
    last_seen_block: int
    gone_by_block: int
    replaced_by: str


def deregistrations(snapshots: Iterable[SubnetSnapshot]) -> list[Deregistration]:
    """Every uid whose hotkey changed between two consecutive snapshots."""
    out = []
    prev: SubnetSnapshot | None = None
    for snap in sorted(snapshots, key=lambda s: s.block):
        if prev is not None:
            before = {n.uid: n for n in prev.neurons}
            for n in snap.neurons:
                old = before.get(n.uid)
                # A new hotkey on the UID, or the same hotkey registered on it again.
                if old is not None and (old.hotkey != n.hotkey
                                        or old.block_at_registration != n.block_at_registration):
                    out.append(Deregistration(n.uid, old.hotkey, prev.block, snap.block, n.hotkey))
        prev = snap
    return out


def build_timeline(
    snapshots: Sequence[SubnetSnapshot],
    hotkey: str,
    places: dict[int, tuple[int | None, int]] | None = None,
) -> list[Event]:
    """Events for ``hotkey``. ``places`` ({block: (place, candidates)}) skips
    working out the eviction line again when the caller already has it."""
    snaps = sorted(snapshots, key=lambda s: s.block)
    events: list[Event] = []
    life: int | None = None  # block_at_registration of the registration being followed
    lives = 0
    last_snap: SubnetSnapshot | None = None

    def new_life() -> None:
        # Each registration is its own life: nothing carries over from the last one.
        nonlocal immunity_end_reported, in_drop, in_danger, had_weights, had_axon, incentives
        immunity_end_reported = in_drop = in_danger = False
        had_weights = had_axon = None
        incentives = []

    immunity_end_reported = in_drop = in_danger = False
    had_weights: bool | None = None
    had_axon: bool | None = None
    incentives: list[float] = []

    for snap in snaps:
        n = snap.by_hotkey(hotkey)
        was_here = last_snap is not None and last_snap.by_hotkey(hotkey) is not None
        if n is None:
            if life is not None and was_here:
                events.append(
                    Event(snap.block, snap.collected_at, "deregistered",
                          {"last_seen_block": last_snap.block})
                )
            in_danger = False
            last_snap = snap
            continue
        if n.block_at_registration != life:
            if life is not None and was_here:
                # Evicted and registered again between two snapshots: it was gone
                # by the time it registered again.
                gone = max(last_snap.block + 1, min(snap.block, n.block_at_registration))
                events.append(
                    Event(gone, snap.collected_at - (snap.block - gone) * 12.0, "deregistered",
                          {"last_seen_block": last_snap.block, "registered_again": True})
                )
            lives += 1
            life = n.block_at_registration
            new_life()
            events.append(
                Event(n.block_at_registration, snap.collected_at
                      - (snap.block - n.block_at_registration) * 12.0,
                      "registered" if lives == 1 else "registered_again",
                      {"uid": n.uid, "first_snapshot": snap.block})
            )
        end = n.block_at_registration + snap.immunity_period
        if not immunity_end_reported and snap.block >= end:
            immunity_end_reported = True
            events.append(Event(end, snap.collected_at - (snap.block - end) * 12.0,
                                "immunity_ended", {"immunity_period": snap.immunity_period}))

        # Own-baseline incentive drop and recovery (miners).
        if not n.validator_permit:
            if len(incentives) >= 3:
                base = statistics.median(incentives[-BASELINE_SNAPSHOTS:])
                if not in_drop and base > 0 and n.incentive < DROP_RATIO * base:
                    in_drop = True
                    events.append(Event(snap.block, snap.collected_at, "incentive_drop",
                                        {"incentive": n.incentive, "baseline": base}))
                elif in_drop and base > 0 and n.incentive >= RECOVER_RATIO * base:
                    in_drop = False
                    events.append(Event(snap.block, snap.collected_at, "incentive_recovered",
                                        {"incentive": n.incentive, "baseline": base}))
            if not in_drop:
                incentives.append(n.incentive)

            has_w = (n.w_in_count or 0) > 0 if n.w_in_count is not None else None
            if had_weights is True and has_w is False:
                events.append(Event(snap.block, snap.collected_at, "weights_lost", {}))
            elif had_weights is False and has_w is True:
                events.append(Event(snap.block, snap.collected_at, "weights_restored",
                                    {"validators": n.w_in_count}))
            if has_w is not None:
                had_weights = has_w

            has_axon = n.axon is not None
            if had_axon is True and not has_axon:
                events.append(Event(snap.block, snap.collected_at, "axon_removed", {}))
            elif had_axon is False and has_axon:
                events.append(Event(snap.block, snap.collected_at, "axon_served",
                                    {"axon": n.axon}))
            had_axon = has_axon

        if places is not None:
            rank, n_candidates = places.get(snap.block, (None, 0))
        else:
            order = eviction_order(snap) if snap.is_full else []
            rank = next((i + 1 for i, c in enumerate(order) if c.uid == n.uid), None)
            n_candidates = len(order)
        danger = rank is not None and rank <= DANGER_RANK
        if danger and not in_danger:
            events.append(Event(snap.block, snap.collected_at, "entered_eviction_zone",
                                {"rank": rank, "candidates": n_candidates}))
        elif in_danger and not danger:
            events.append(Event(snap.block, snap.collected_at, "left_eviction_zone",
                                {"rank": rank}))
        in_danger = danger
        last_snap = snap

    return sorted(events, key=lambda e: e.block)
