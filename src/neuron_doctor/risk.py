"""Deregistration (eviction) risk, from the chain's own rule.

This follows subtensor's ``get_neuron_to_prune`` (pallets/subtensor/src/subnets/
registration.rs). On a full subnet a new registration evicts the non-immune
neuron with the lowest emission; ties go to the older registration block, then
the lower uid. A neuron is immune while ``block - registered_at <
immunity_period``. The subnet owner's hotkey and, up to ``owner_immune_limit``
in all, the owner coldkey's oldest registrations are never evicted. Validators
get no special treatment. Immunity is a preference, not a guarantee: when
pruning would leave ``MinNonImmuneUids`` (10 on every subnet we read) or fewer
non-immune neurons, the chain evicts the lowest-emission immune neuron instead.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .models import BLOCK_SECONDS, NeuronRecord, SubnetSnapshot

BLOCKS_PER_DAY = int(86400 / BLOCK_SECONDS)


def immunity_left(n: NeuronRecord, snap: SubnetSnapshot) -> int:
    """Blocks of immunity left (0 when no longer immune)."""
    return max(0, snap.immunity_period - (snap.block - n.block_at_registration))


DEFAULT_MIN_NON_IMMUNE = 10  # MinNonImmuneUids; read 10 on all eight watched subnets


def min_non_immune(snap: SubnetSnapshot) -> int:
    v = (snap.hyperparams or {}).get("min_non_immune_uids")
    return int(v) if isinstance(v, int | float) and v >= 0 else DEFAULT_MIN_NON_IMMUNE


# The rule works on plain rows, so the store's fast paths use the same code:
# (uid, hotkey, coldkey, block_at_registration, emission)
Row = tuple[int, str, str, int, int]


def line_rows(snap: SubnetSnapshot, rows: Iterable[Row]) -> list[Row]:
    """The chain's prune order over ``rows``, next-to-be-evicted first."""
    rows = list(rows)
    protected = _owner_immune(snap, rows)
    pool = [r for r in rows if r[0] not in protected]
    free = [r for r in pool if snap.block - r[3] >= snap.immunity_period]
    immune = [r for r in pool if snap.block - r[3] < snap.immunity_period]
    # With 10 or fewer non-immune left the chain prunes an immune neuron; with no
    # immune one either it prunes nobody (registration fails: NoNeuronIdAvailable).
    candidates = free if len(free) > min_non_immune(snap) else immune
    return sorted(candidates, key=lambda r: (r[4], r[3], r[0]))


def _owner_immune(snap: SubnetSnapshot, rows: list[Row]) -> set[int]:
    limit = max(snap.owner_immune_limit, 1)  # the chain's minimum limit is 1
    mine = sorted((r for r in rows if snap.owner_coldkey and r[2] == snap.owner_coldkey),
                  key=lambda r: (r[3], r[0]))[:limit]
    uids = [r[0] for r in mine]
    owner = next((r for r in rows if snap.owner_hotkey and r[1] == snap.owner_hotkey), None)
    if owner is not None and owner[0] not in uids:
        uids = ([owner[0]] + uids)[:limit]
    return set(uids)


def _rows(snap: SubnetSnapshot) -> list[Row]:
    return [(n.uid, n.hotkey, n.coldkey, n.block_at_registration, n.emission_rao)
            for n in snap.neurons]


def owner_immune_uids(snap: SubnetSnapshot) -> set[int]:
    """UIDs the chain never evicts: the owner's hotkey first, then the owner
    coldkey's oldest registrations, ``owner_immune_limit`` in all."""
    return _owner_immune(snap, _rows(snap))


def eviction_order(snap: SubnetSnapshot) -> list[NeuronRecord]:
    """Neurons that the next registrations would evict, next-to-be-evicted first.

    Normally the non-immune neurons; when 10 or fewer of them are left
    (``MinNonImmuneUids``), the immune ones, since the chain then evicts the
    lowest-emission immune neuron.
    """
    by_uid = {n.uid: n for n in snap.neurons}
    return [by_uid[r[0]] for r in line_rows(snap, _rows(snap))]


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
