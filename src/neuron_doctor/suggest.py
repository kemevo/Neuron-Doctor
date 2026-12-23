"""Pick demo / starter watch targets from recorded data.

For each subnet: a miner near the front of the eviction line (5th by default,
so a warning can come before the eviction itself),
a mid-table miner, and the validator with the most stake. All are public
hotkeys taken from the newest snapshot; nothing here is synthetic.
"""

from __future__ import annotations

from .config import WatchTarget
from .models import SubnetSnapshot
from .risk import eviction_order


def suggest_targets(snap: SubnetSnapshot, at_risk_place: int = 5) -> list[WatchTarget]:
    out: list[WatchTarget] = []
    order = [n for n in eviction_order(snap) if not n.validator_permit]
    if order:
        pick = order[min(max(at_risk_place, 1), len(order)) - 1]
        out.append(WatchTarget(snap.netuid, pick.hotkey, f"sn{snap.netuid}-at-risk", "miner"))
    miners = sorted(
        (n for n in snap.neurons if not n.validator_permit), key=lambda n: n.emission_rao
    )
    if miners:
        mid = miners[len(miners) // 2]
        if not out or mid.hotkey != out[0].hotkey:
            out.append(WatchTarget(snap.netuid, mid.hotkey, f"sn{snap.netuid}-mid-miner", "miner"))
    validators = sorted(
        (n for n in snap.neurons if n.validator_permit and n.hotkey != snap.owner_hotkey),
        key=lambda n: -n.total_stake_rao,
    )
    if validators:
        out.append(
            WatchTarget(snap.netuid, validators[0].hotkey, f"sn{snap.netuid}-top-validator",
                        "validator")
        )
    return out


def to_yaml(targets: list[WatchTarget]) -> str:
    lines = ["watch:"]
    for t in targets:
        lines += [
            f"  - netuid: {t.netuid}",
            f"    hotkey: {t.hotkey}",
            f"    label: {t.label}",
            f"    role: {t.role}",
        ]
    return "\n".join(lines) + "\n"
