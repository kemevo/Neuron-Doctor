"""Deregistration (eviction) risk, from the chain's own rule.

On a full subnet a new registration evicts the non-immune neuron with the
lowest emission; ties go to the older registration block, then the lower uid.
A neuron is immune for ``immunity_period`` blocks after it registers, and the
subnet owner may designate up to ``owner_immune_limit`` of its own neurons as
immune. Validators get no special treatment from this rule. Immunity is a
preference, not a guarantee: when every neuron is immune, the lowest-emission
immune neuron is evicted anyway (owner-immune neurons excepted).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .models import BLOCK_SECONDS, NeuronRecord, SubnetSnapshot

BLOCKS_PER_DAY = int(86400 / BLOCK_SECONDS)


def immunity_left(n: NeuronRecord, snap: SubnetSnapshot) -> int:
    """Blocks of immunity left (0 when no longer immune)."""
    return max(0, snap.immunity_period - (snap.block - n.block_at_registration))


def owner_immune_uids(snap: SubnetSnapshot) -> set[int]:
    """UIDs protected as owner-immune.

    Approximation: the chain keeps a per-subnet list; we treat the owner's
    hotkey and, up to the limit, the owner's coldkey's other neurons (highest
    emission first) as protected. Reported as an assumption in diagnoses.
    """
    protected: set[int] = set()
    owner = snap.by_hotkey(snap.owner_hotkey) if snap.owner_hotkey else None
    if owner is not None:
        protected.add(owner.uid)
    limit = max(snap.owner_immune_limit, 0)
    if limit and snap.owner_coldkey:
        mine = sorted(
            (n for n in snap.neurons if n.coldkey == snap.owner_coldkey and n.uid not in protected),
            key=lambda n: -n.emission_rao,
        )
        for n in mine[: max(0, limit - len(protected))]:
            protected.add(n.uid)
    return protected


def eviction_order(snap: SubnetSnapshot) -> list[NeuronRecord]:
    """Neurons that the next registrations would evict, next-to-be-evicted first.

    Normally the non-immune neurons; if every neuron is immune, the immune ones,
    since the chain then evicts the lowest-emission immune neuron.
    """
    protected = owner_immune_uids(snap)
    pool = [n for n in snap.neurons if n.uid not in protected]
    candidates = [n for n in pool if immunity_left(n, snap) == 0] or pool
    return sorted(candidates, key=lambda n: (n.emission_rao, n.block_at_registration, n.uid))


def rank_when_immunity_ends(snap: SubnetSnapshot, uid: int) -> tuple[int | None, int]:
    """(place in line, candidates) for ``uid`` if its immunity were over now.

    Everyone else is ranked as they are, so this is the place it would take the
    moment its immunity runs out if emissions did not change.
    """
    import copy

    s = copy.copy(snap)
    s.neurons = [copy.copy(n) for n in snap.neurons]
    for n in s.neurons:
        if n.uid == uid:
            n.block_at_registration = snap.block - snap.immunity_period - 1
    order = eviction_order(s)
    rank = next((i + 1 for i, c in enumerate(order) if c.uid == uid), None)
    return rank, len(order)


def registrations_per_day(history: Iterable[SubnetSnapshot], window_days: float = 3.0) -> float:
    """Observed registrations per day over the last ``window_days`` of history.

    Every distinct (uid, block_at_registration) pair seen in the window counts
    once. The window starts no earlier than the first snapshot, because before
    that only the registrations that survived are visible. With a single
    snapshot this falls back to the survivors, which undercounts churn.
    """
    snaps = sorted(history, key=lambda s: s.block)
    if not snaps:
        return 0.0
    head = snaps[-1].block
    window = int(window_days * BLOCKS_PER_DAY)
    start = max(head - window, snaps[0].block)
    if start >= head:  # one snapshot: look back over the full window
        start = head - window
    seen: set[tuple[int, int]] = set()
    for s in snaps:
        if s.block < start:
            continue
        for n in s.neurons:
            if start < n.block_at_registration <= head:
                seen.add((n.uid, n.block_at_registration))
    return len(seen) * BLOCKS_PER_DAY / (head - start)


@dataclass
class EvictionRisk:
    hotkey: str
    registered: bool
    uid: int | None = None
    immunity_blocks_left: int = 0
    subnet_full: bool = False
    rank: int | None = None  # 1 = next to be evicted; None while immune
    candidates: int = 0
    registrations_per_day: float = 0.0
    eta_hours: float | None = None  # rough: rank / registration rate

    @property
    def immune(self) -> bool:
        return self.immunity_blocks_left > 0


def assess(
    snap: SubnetSnapshot,
    hotkey: str,
    history: Iterable[SubnetSnapshot] = (),
    *,
    order: list[NeuronRecord] | None = None,
    rate: float | None = None,
) -> EvictionRisk:
    """Risk for one hotkey. ``order`` and ``rate`` may be precomputed per snapshot."""
    n = snap.by_hotkey(hotkey)
    if n is None:
        return EvictionRisk(hotkey=hotkey, registered=False, subnet_full=snap.is_full)
    order = eviction_order(snap) if order is None else order
    rank = next((i + 1 for i, c in enumerate(order) if c.uid == n.uid), None)
    if rate is None:
        rate = registrations_per_day(list(history) or [snap])
    eta = None
    if rank is not None and snap.is_full and rate > 0:
        eta = rank / rate * 24.0
    return EvictionRisk(
        hotkey=hotkey,
        registered=True,
        uid=n.uid,
        immunity_blocks_left=immunity_left(n, snap),
        subnet_full=snap.is_full,
        rank=rank,
        candidates=len(order),
        registrations_per_day=rate,
        eta_hours=eta,
    )
