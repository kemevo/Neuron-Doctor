"""Survival simulator: what would change the eviction outlook of one neuron?

Every scenario reruns the same ``eviction_order`` the live checks use, with the
neuron's emission (or the registration rate) changed and everything else held
as it is now. The results are conditional on that: other neurons' emissions
and the registration rate move in reality.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

from .models import SubnetSnapshot
from .risk import eviction_order, immunity_left

DEFAULT_EMISSION_CHANGES = (0.0, 10.0, 25.0, 50.0, 100.0)
DEFAULT_SAFE_RANKS = (5, 10, 20)


@dataclass
class Scenario:
    emission_change_pct: float
    rate_change_pct: float
    rank: int | None
    candidates: int
    eta_hours: float | None


@dataclass
class Target:
    """Emission needed to be outside the first ``places`` in line."""

    places: int
    emission_rao: int | None  # None: fewer candidates than that, so it cannot be done
    change_pct: float | None  # None when the emission now is 0 (no percentage)
    already: bool = False


@dataclass
class Simulation:
    netuid: int
    hotkey: str
    block: int
    registered: bool
    subnet_full: bool
    emission_rao: int = 0
    immunity_blocks_left: int = 0
    registrations_per_day: float = 0.0
    scenarios: list[Scenario] = field(default_factory=list)
    targets: list[Target] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)


def _with_emission(snap: SubnetSnapshot, uid: int, emission: int) -> SubnetSnapshot:
    copy_ = copy.copy(snap)
    copy_.neurons = [copy.copy(n) for n in snap.neurons]
    for n in copy_.neurons:
        if n.uid == uid:
            n.emission_rao = emission
    return copy_


def _rank(snap: SubnetSnapshot, uid: int, *, ignore_immunity: bool) -> tuple[int | None, int]:
    if ignore_immunity:
        snap = copy.copy(snap)
        snap.neurons = [copy.copy(n) for n in snap.neurons]
        for n in snap.neurons:
            if n.uid == uid:
                n.block_at_registration = snap.block - snap.immunity_period - 1
    order = eviction_order(snap)
    rank = next((i + 1 for i, c in enumerate(order) if c.uid == uid), None)
    return rank, len(order)


def simulate(
    snap: SubnetSnapshot,
    hotkey: str,
    registrations_per_day: float,
    *,
    emission_changes: tuple[float, ...] = DEFAULT_EMISSION_CHANGES,
    rate_changes: tuple[float, ...] = (0.0, 100.0),
    safe_ranks: tuple[int, ...] = DEFAULT_SAFE_RANKS,
) -> Simulation:
    me = snap.by_hotkey(hotkey)
    sim = Simulation(snap.netuid, hotkey, snap.block, me is not None, snap.is_full,
                     registrations_per_day=registrations_per_day)
    if me is None:
        sim.assumptions.append("This hotkey is not registered on this subnet.")
        return sim
    sim.emission_rao = me.emission_rao
    sim.immunity_blocks_left = immunity_left(me, snap)
    immune = sim.immunity_blocks_left > 0
    sim.assumptions.append(
        "Other neurons' emissions stay as they are now"
        + ("." if not immune else ", and the ranks are for when immunity ends.")
    )
    if not snap.is_full:
        sim.assumptions.append("The subnet is not full, so a registration evicts no one yet.")

    for r in rate_changes:
        rate = registrations_per_day * (1 + r / 100)
        for e in emission_changes:
            if r and e:
                continue  # one variable at a time keeps the table readable
            if e and not me.emission_rao:
                continue  # a percentage of nothing changes nothing
            emission = int(me.emission_rao * (1 + e / 100))
            rank, cands = _rank(_with_emission(snap, me.uid, emission), me.uid,
                                ignore_immunity=immune)
            eta = rank / rate * 24 if rank and rate > 0 and snap.is_full else None
            sim.scenarios.append(Scenario(e, r, rank, cands, eta))

    # Emission needed to be outside the first N: beat the N-th other candidate.
    base = _with_emission(snap, me.uid, me.emission_rao)
    others = [n for n in eviction_order(base) if n.uid != me.uid]
    if immune:
        others = [n for n in _order_if_not_immune(base, me.uid) if n.uid != me.uid]
    # (the immune case ranks it among today's candidates, as rank_when_immunity_ends does)
    rank_now = sim.scenarios[0].rank if sim.scenarios else None
    for places in safe_ranks:
        if len(others) < places:
            sim.targets.append(Target(places, None, None))
            continue
        if rank_now is not None and rank_now > places:
            sim.targets.append(Target(places, me.emission_rao, 0.0, already=True))
            continue
        nth = others[places - 1]
        # One rao more than the N-th other candidate puts it behind that one
        # whatever the tie-break (older registration, then lower uid, goes first).
        need = nth.emission_rao + 1
        pct = ((need - me.emission_rao) / me.emission_rao * 100) if me.emission_rao else None
        sim.targets.append(Target(places, need, pct))
    return sim


def _order_if_not_immune(snap: SubnetSnapshot, uid: int):
    s = copy.copy(snap)
    s.neurons = [copy.copy(n) for n in snap.neurons]
    for n in s.neurons:
        if n.uid == uid:
            n.block_at_registration = snap.block - snap.immunity_period - 1
    return eviction_order(s)
