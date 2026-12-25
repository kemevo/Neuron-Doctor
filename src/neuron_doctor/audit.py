"""Check the eviction model against what the chain actually did.

For every deregistration seen in the recording (a UID whose hotkey changed
between two snapshots), look at the last snapshot that still had the old
hotkey and ask: where was it in the eviction order the tool computes, was it
immune, and if so, could its immunity have run out before it went?
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from .models import SubnetSnapshot
from .risk import eviction_order, immunity_left, min_non_immune, owner_immune_uids


@dataclass
class EvictionCheck:
    hotkey: str
    uid: int
    last_seen_block: int
    gone_by_block: int
    category: str
    immunity_left: int  # blocks, at the last snapshot that had it
    rank: int | None  # place in the computed eviction order (1 = next)
    rank_by_pruning_score: int | None  # same candidates, ordered by the chain's pruning score
    candidates: int
    immunity_period: int
    immunity_period_changed: bool
    owner_immune: bool
    validator: bool = False


@dataclass
class AuditResult:
    netuid: int
    checks: list[EvictionCheck] = field(default_factory=list)

    def summary(self) -> dict:
        cats = Counter(c.category for c in self.checks)
        def bucket(r):
            return ("1" if r == 1 else "2-3" if r and r <= 3 else
                    "4-10" if r and r <= 10 else "over 10" if r else "not ranked")

        evictions = [c for c in self.checks if c.category != "hotkey_swapped"]
        normal = [c for c in self.checks if c.category == "not_immune"]
        ranks = Counter(bucket(c.rank) for c in normal)
        pruning = Counter(bucket(c.rank_by_pruning_score) for c in normal)
        return {
            "netuid": self.netuid,
            "uid_changes": len(self.checks),
            "hotkey_swaps": len(self.checks) - len(evictions),
            "deregistrations": len(evictions),
            "validators_evicted": sum(1 for c in evictions if c.validator),
            "by_category": dict(sorted(cats.items())),
            "rank_when_last_seen_not_immune": dict(sorted(ranks.items())),
            "rank_by_pruning_score_not_immune": dict(sorted(pruning.items())),
        }


CATEGORIES = {
    "hotkey_swapped": "not an eviction: a new hotkey took over the UID with the same "
    "coldkey and registration block (the chain's hotkey swap)",
    "not_immune": "past immunity when last seen (the normal case)",
    "immunity_ended_between_snapshots": "immune when last seen, but immunity ran out "
    "before the next snapshot",
    "all_immune": "10 or fewer neurons were past immunity (MinNonImmuneUids), so the "
    "lowest-emission immune one goes",
    "owner_immune": "the owner-immune approximation protected it",
    "immune_evicted": "still immune for longer than the gap to the next snapshot",
    "seen_once": "seen in one snapshot only",
}


def is_hotkey_swap(old, new) -> bool:
    """A UID whose hotkey changed but kept its coldkey and registration block.

    The chain's hotkey swap moves the UID to the new hotkey and keeps
    ``block_at_registration``; an eviction gives the UID a new registration block.
    All seven such cases in the recording were confirmed on chain as
    ``HotkeySwappedOnSubnet`` events.
    """
    return (old.hotkey != new.hotkey and old.coldkey == new.coldkey
            and old.block_at_registration == new.block_at_registration)


def audit(snapshots: Iterable[SubnetSnapshot]) -> AuditResult:
    result: AuditResult | None = None
    prev: SubnetSnapshot | None = None
    seen: Counter = Counter()
    for snap in snapshots:
        if result is None:
            result = AuditResult(snap.netuid)
        if prev is not None:
            before = {n.uid: n for n in prev.neurons}
            order = None
            for n in snap.neurons:
                old = before.get(n.uid)
                if old is None or old.hotkey == n.hotkey:
                    continue
                if order is None:
                    order = eviction_order(prev)
                    non_immune = [
                        x for x in prev.neurons
                        if immunity_left(x, prev) == 0 and x.uid not in owner_immune_uids(prev)
                    ]
                    protected = owner_immune_uids(prev)
                    by_pruning = sorted(
                        order, key=lambda x: (x.pruning_score, x.block_at_registration, x.uid)
                    )
                left = immunity_left(old, prev)
                rank = next((i + 1 for i, c in enumerate(order) if c.uid == old.uid), None)
                prank = next((i + 1 for i, c in enumerate(by_pruning) if c.uid == old.uid), None)
                if is_hotkey_swap(old, n):
                    cat = "hotkey_swapped"
                elif seen[old.hotkey] < 2:
                    cat = "seen_once"
                elif old.uid in protected:
                    cat = "owner_immune"
                elif left == 0:
                    cat = "not_immune"
                elif len(non_immune) <= min_non_immune(prev):
                    cat = "all_immune"
                elif left <= snap.block - prev.block:
                    cat = "immunity_ended_between_snapshots"
                else:
                    cat = "immune_evicted"
                result.checks.append(EvictionCheck(
                    hotkey=old.hotkey, uid=old.uid, last_seen_block=prev.block,
                    gone_by_block=snap.block, category=cat, immunity_left=left, rank=rank,
                    rank_by_pruning_score=prank,
                    candidates=len(order), immunity_period=prev.immunity_period,
                    immunity_period_changed=prev.immunity_period != snap.immunity_period,
                    owner_immune=old.uid in protected, validator=old.validator_permit,
                ))
        for n in snap.neurons:
            seen[n.hotkey] += 1
        prev = snap
    if result is None:
        raise ValueError("no snapshots")
    return result
