"""Subnet rule changes: hyperparameters compared between consecutive snapshots.

A miner's place in the eviction line can move without any change on its side
when the subnet owner changes the rules (a shorter immunity, fewer UIDs, a new
weights setting). Every snapshot records the subnet's hyperparameters as read
at that block, so a change shows up as two consecutive snapshots that disagree.
A value missing from either snapshot is never read as a change.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from .models import SubnetSnapshot

# The settings that bear on registration, eviction or scoring, with a plain name.
WATCHED: dict[str, str] = {
    "immunity_period": "immunity period (blocks)",
    "max_uids": "maximum UIDs",
    "tempo": "tempo (blocks per epoch)",
    "activity_cutoff": "activity cutoff (blocks)",
    "commit_reveal_weights_enabled": "commit-reveal of weights",
    "commit_reveal_period": "commit-reveal period",
    "registration_allowed": "registration allowed",
    "max_regs_per_block": "registrations per block",
    "target_regs_per_interval": "target registrations per interval",
    "min_burn": "minimum registration burn",
    "max_burn": "maximum registration burn",
    "max_validators": "maximum validators",
    "weights_rate_limit": "weights rate limit",
    "max_weights_limit": "maximum weight per miner",
    "min_allowed_weights": "minimum weights per validator",
    "liquid_alpha_enabled": "liquid alpha",
    "yuma_version": "Yuma consensus version",
}


@dataclass
class Change:
    netuid: int
    block: int  # first snapshot with the new value
    previous_block: int  # last snapshot with the old value
    at: float
    key: str
    name: str
    before: Any
    after: Any
    impact: str | None = None
    neurons_affected: int | None = None


def values(snap: SubnetSnapshot) -> dict[str, Any]:
    out = {k: v for k, v in (snap.hyperparams or {}).items() if k in WATCHED}
    if snap.max_uids:
        out["max_uids"] = snap.max_uids
    if snap.immunity_period is not None:
        out["immunity_period"] = snap.immunity_period
    return out


def impact(key: str, before: Any, after: Any,
           snap: SubnetSnapshot) -> tuple[str | None, int | None]:
    """What a change means, in words, and how many neurons it moves (when known)."""
    try:
        if key == "immunity_period":
            b, a = int(before), int(after)

            def immune(n, period):
                return snap.block - n.block_at_registration < period
            flipped = sum(1 for n in snap.neurons if immune(n, b) != immune(n, a))
            if a < b:
                return (f"immunity shorter by {b - a} blocks: {flipped} neurons lost their "
                        "protection at once and joined the eviction line", flipped)
            return (f"immunity longer by {a - b} blocks: {flipped} neurons are protected again",
                    flipped)
        if key == "max_uids":
            b, a = int(before), int(after)
            if a < b:
                over = max(0, len(snap.neurons) - a)
                return f"{b - a} fewer UIDs: the subnet is full sooner", over
            return f"{a - b} more UIDs: room for new registrations without evictions", None
        if key == "registration_allowed" and not after:
            return "registration closed: no new registrations, so no evictions by them", None
        if key == "activity_cutoff":
            return ("validators must set weights within "
                    f"{int(after)} blocks instead of {int(before)} to stay active"), None
        if key in ("commit_reveal_weights_enabled", "commit_reveal_period"):
            return "weights on chain now lag validators' scores differently", None
    except (TypeError, ValueError):
        return None, None
    return None, None


def diff(prev: SubnetSnapshot, snap: SubnetSnapshot) -> list[Change]:
    """Watched settings whose value differs between two consecutive snapshots."""
    old, new = values(prev), values(snap)
    out = []
    for key in sorted(set(old) & set(new)):
        if old[key] != new[key]:
            impact_text, n = impact(key, old[key], new[key], snap)
            out.append(Change(snap.netuid, snap.block, prev.block, snap.collected_at, key,
                              WATCHED[key], old[key], new[key], impact_text, n))
    return out


def changes(snapshots: Iterable[SubnetSnapshot]) -> list[Change]:
    out: list[Change] = []
    prev = None
    for snap in sorted(snapshots, key=lambda s: s.block):
        if prev is not None:
            out.extend(diff(prev, snap))
        prev = snap
    return out
