"""Validator X-Ray: which validators weight a miner, and which stopped.

Compares each validator's weight on one miner now with its weight over an
earlier window, and says what changed on the validator's side too: did it stop
setting weights for everyone, lose its permit, or keep weighting other miners
and drop this one? Validators are tracked by hotkey, so a reassigned UID does
not mix two validators' histories; the miner is followed by hotkey as well.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from .store import Store

STOPPED = "stopped"
REDUCED = "reduced"
IMPROVED = "improved"
NEW = "new"
NORMAL = "normal"


@dataclass
class ValidatorView:
    hotkey: str
    uid: int | None
    weight_before: float  # median over the earlier window, 0..1 of its weights
    weight_now: float
    status: str
    share_of_previous_weight: float  # stake-weighted share of the miner's earlier support
    permit_now: bool
    sets_weights_now: bool
    miners_weighted_before: int
    miners_weighted_now: int
    reason: str = ""
    # Stake-weighted share of the miner's support now (weight x stake, normalised).
    share_now: float = 0.0


def concentration(shares: list[float]) -> dict:
    """How much of a miner's support rests on few validators (HHI, effective count).

    ``shares`` are each validator's part of the support, any scale; zeros are
    ignored. Eight equal validators give HHI 0.125 and an effective count of 8.
    """
    xs = sorted((x for x in shares if x > 0), reverse=True)
    total = sum(xs)
    if total <= 0:
        return {"validators": 0, "top1": None, "top3": None, "top5": None,
                "hhi": None, "effective": None, "level": "none"}
    xs = [x / total for x in xs]
    hhi = sum(x * x for x in xs)
    top1 = xs[0]
    level = ("high" if top1 >= 0.5 or hhi >= 0.25 else
             "moderate" if top1 >= 0.25 or hhi >= 0.15 else "low")
    return {"validators": len(xs), "top1": round(top1, 4), "top3": round(sum(xs[:3]), 4),
            "top5": round(sum(xs[:5]), 4), "hhi": round(hhi, 4),
            "effective": round(1 / hhi, 2), "level": level}


@dataclass
class XRay:
    netuid: int
    hotkey: str
    block: int
    baseline_blocks: tuple[int, int] | None
    snapshots_with_weights: int
    validators: list[ValidatorView] = field(default_factory=list)
    note: str = ""
    # On commit-reveal subnets the weights on chain lag the validators' real
    # scores by the reveal period, so a change shows up late.
    commit_reveal: bool = False
    # Concentration of the stake-weighted support, in the earlier window and now.
    concentration_before: dict = field(default_factory=dict)
    concentration_now: dict = field(default_factory=dict)

    @property
    def stopped(self) -> list[ValidatorView]:
        return [v for v in self.validators if v.status == STOPPED]

    def headline(self) -> str:
        if self.note:
            return self.note
        lost = self.stopped
        if not lost:
            weighting = sum(1 for v in self.validators if v.weight_now > 0)
            return f"{weighting} validators weight this miner; none stopped in the window."
        share = sum(v.share_of_previous_weight for v in lost)
        names = len(lost)
        if names == 1:
            return (f"1 validator stopped weighting this miner. "
                    f"It gave {share:.0%} of its earlier support (weight × stake).")
        return (f"{names} validators stopped weighting this miner. "
                f"Together they gave {share:.0%} of its earlier support (weight × stake).")


def _miner_weight(row: dict[int, float], uid: int | None) -> float:
    return row.get(uid, 0.0) if uid is not None else 0.0


def xray(
    store: Store,
    netuid: int,
    hotkey: str,
    block: int | None = None,
    *,
    window_blocks: int = 7200,
) -> XRay:
    """X-Ray of ``hotkey`` as of ``block`` (default: latest), against the window before."""
    blocks = store.weight_blocks(netuid, None, block)
    if not blocks:
        return XRay(netuid, hotkey, block or 0, None, 0,
                    note="No validator weights are recorded for this subnet yet.")
    now_block = blocks[-1]
    window = [b for b in blocks if now_block - window_blocks <= b <= now_block]
    if len(window) < 2:
        return XRay(netuid, hotkey, now_block, None, len(window),
                    note="Not enough weight history yet to compare (need two snapshots).")
    base = window[: max(1, len(window) // 3)]

    def view(b: int):
        snap = store.load(netuid, b)
        me = snap.by_hotkey(hotkey) if snap else None
        return snap, (me.uid if me else None), store.load_weights(netuid, b)

    now_snap, now_uid, now_w = view(now_block)
    if now_uid is None and not any(view(b)[1] is not None for b in base):
        return XRay(netuid, hotkey, now_block, None, len(window),
                    note="This hotkey is not registered on this subnet in the window.")

    before: dict[str, list[float]] = {}
    before_rows: dict[str, list[int]] = {}
    stake: dict[str, float] = {}
    for b in base:
        snap, uid, w = view(b)
        by_hk = {n.hotkey: n for n in snap.neurons} if snap else {}
        for vhk, (_vuid, row) in w.items():
            before.setdefault(vhk, []).append(_miner_weight(row, uid))
            before_rows.setdefault(vhk, []).append(len(row))
            if vhk in by_hk:
                stake[vhk] = float(by_hk[vhk].total_stake_rao)
    now_by_hk = {n.hotkey: n for n in now_snap.neurons} if now_snap else {}

    support = {v: statistics.median(ws) * stake.get(v, 0.0) for v, ws in before.items()}
    total_support = sum(support.values())
    # Support now uses each validator's stake now (the earlier stake if it is gone).
    support_now = {}
    for vhk, (_vuid, row_now) in now_w.items():
        n = now_by_hk.get(vhk)
        st = float(n.total_stake_rao) if n is not None else stake.get(vhk, 0.0)
        support_now[vhk] = _miner_weight(row_now, now_uid) * st
    total_now = sum(support_now.values())

    out: list[ValidatorView] = []
    for vhk in sorted(set(before) | set(now_w)):
        w_before = statistics.median(before[vhk]) if vhk in before else 0.0
        vuid, row_now = now_w.get(vhk, (None, {}))
        w_now = _miner_weight(row_now, now_uid)
        if w_before == 0 and w_now == 0:
            continue
        n = now_by_hk.get(vhk)
        permit = bool(n and n.validator_permit)
        sets = vhk in now_w and bool(row_now)
        rows_before = int(statistics.median(before_rows.get(vhk, [0])))
        if w_before > 0 and w_now == 0:
            status = STOPPED
        elif w_before == 0:
            status = NEW
        elif w_now < 0.5 * w_before:
            status = REDUCED
        elif w_now > 1.5 * w_before:
            status = IMPROVED
        else:
            status = NORMAL
        reason = ""
        if status in (STOPPED, REDUCED):
            if n is None:
                reason = "this validator is no longer registered"
            elif not permit:
                reason = "it lost its validator permit"
            elif not sets:
                reason = "it stopped setting weights for every miner"
            elif now_uid is None:
                reason = "this miner is no longer registered"
            else:
                reason = (f"it still weights {len(row_now)} miners, so it dropped this one"
                          if status == STOPPED else
                          f"it still weights {len(row_now)} miners but gives this one less")
        out.append(ValidatorView(
            hotkey=vhk, uid=vuid if vuid is not None else (n.uid if n else None),
            weight_before=w_before, weight_now=w_now, status=status,
            share_of_previous_weight=(support.get(vhk, 0.0) / total_support)
            if total_support > 0 else 0.0,
            permit_now=permit, sets_weights_now=sets,
            miners_weighted_before=rows_before, miners_weighted_now=len(row_now),
            reason=reason,
            share_now=(support_now.get(vhk, 0.0) / total_now) if total_now > 0 else 0.0,
        ))
    order = {STOPPED: 0, REDUCED: 1, NEW: 2, IMPROVED: 3, NORMAL: 4}
    out.sort(key=lambda v: (order[v.status], -v.share_of_previous_weight))
    hyper = (now_snap.hyperparams or {}) if now_snap else {}
    return XRay(
        netuid, hotkey, now_block, (base[0], base[-1]), len(window), out,
        commit_reveal=bool(hyper.get("commit_reveal_weights_enabled")),
        concentration_before=concentration(list(support.values())),
        concentration_now=concentration(list(support_now.values())),
    )
