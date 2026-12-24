"""How often the root cause analysis names the right reason for a miner's drop.

An *event* is the first snapshot where a miner's emission is at least 30% below
its own median a day earlier (the change root cause analysis reports), with the
same registration and with weights stored then and a day earlier. Each event is
diagnosed exactly as the site would, from the recorded history up to that block.

The reference answer comes from a different calculation on the same snapshots:

* the drop in emission is split into the subnet's total miner emission and the
  miner's share of it. If the subnet's part is at least half the drop, the
  reference is ``subnet``.
* otherwise the miner's stake-weighted support (each validator's stake share
  times its normalised weight on the miner) is compared with a day earlier. If
  validators that weighted it then and give it nothing now account for at least
  half the lost support, the reference is ``validators_stopped``; otherwise
  ``share_fell`` (the same validators give it less).

Both read the same public chain data, so agreement shows that the analysis picks
the reason the weight arithmetic points to; it is not a check against what the
operators knew. ``support_tracks_share`` says how well the support model follows
the real change in share, which bounds how far the reference itself can be trusted.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, deque
from typing import Any

from .models import BLOCK_SECONDS, SubnetSnapshot
from .rca import BASELINE_HOURS, CHANGE_WINDOW_HOURS, diagnose
from .store import Store

DROP_PCT = 30.0
DROP_CODES = {
    "SUBNET_WIDE_DROP": "subnet",
    "VALIDATORS_NOT_WEIGHTING": "validators_stopped",
    "AXON_NOT_SERVED": "validators_stopped",
    "OUTPERFORMED": "share_fell",
}
CLASSES = ("subnet", "validators_stopped", "share_fell")
METHOD = (
    "Events: first snapshot where a miner's emission is 30% or more below its median a day "
    "earlier, same registration, weights stored. Reference: subnet if the subnet's total "
    "miner emission explains half the drop or more; otherwise validators_stopped if "
    "validators that stopped weighting the miner explain half the lost stake-weighted "
    "support or more; otherwise share_fell. Both use the same chain data."
)


def _blocks(hours: float) -> int:
    return int(hours * 3600 / BLOCK_SECONDS)


def _miner_total(s: SubnetSnapshot) -> float:
    return float(sum(n.emission_rao for n in s.neurons if not n.validator_permit))


def _support(snap: SubnetSnapshot, weights: dict, uid: int) -> dict[str, float]:
    """Each validator's stake share times its normalised weight on ``uid``."""
    by_hk = {n.hotkey: n for n in snap.neurons}
    stakes = {v: float(by_hk[v].total_stake_rao) for v in weights if v in by_hk}
    total = sum(stakes.values()) or 1.0
    out = {}
    for v, (_vuid, row) in weights.items():
        tot = sum(row.values())
        if v in stakes and tot > 0:
            out[v] = stakes[v] / total * row.get(uid, 0.0) / tot
    return out


def reference(now: SubnetSnapshot, now_w: dict, base: list[tuple[SubnetSnapshot, dict]],
              hotkey: str) -> dict[str, Any] | None:
    """The weight arithmetic's answer for one event, or None if it cannot be computed."""
    me = now.by_hotkey(hotkey)
    if me is None:
        return None
    rows = [(s, w, s.by_hotkey(hotkey)) for s, w in base]
    rows = [(s, w, r) for s, w, r in rows if r is not None and r.uid == me.uid
            and r.block_at_registration == me.block_at_registration]
    if not rows:
        return None
    e_before = statistics.median(r.emission_rao for _s, _w, r in rows)
    m_before = statistics.median(_miner_total(s) for s, _w, _r in rows)
    m_now = _miner_total(now)
    if e_before <= 0 or m_before <= 0 or m_now <= 0 or me.emission_rao <= 0:
        # A drop to zero has no logarithm; split it by support alone.
        subnet_part = 0.0
        share_ratio = None
    else:
        total = math.log(me.emission_rao / e_before)
        subnet = math.log(m_now / m_before)
        subnet_part = subnet / total if total < 0 else 0.0
        share_ratio = (me.emission_rao / m_now) / (e_before / m_before)
    before: dict[str, list[float]] = {}
    for s, w, r in rows:
        for v, x in _support(s, w, r.uid).items():
            before.setdefault(v, []).append(x)
    sup_before = {v: statistics.median(xs) for v, xs in before.items()}
    sup_now = _support(now, now_w, me.uid)
    lost = stopped = 0.0
    for v, b in sup_before.items():
        d = sup_now.get(v, 0.0) - b
        if d < 0:
            lost -= d
            if b > 0 and sup_now.get(v, 0.0) == 0:
                stopped -= d
    total_before = sum(sup_before.values())
    total_now = sum(sup_now.values())
    if subnet_part >= 0.5:
        cls = "subnet"
    elif lost > 0 and stopped >= 0.5 * lost:
        cls = "validators_stopped"
    else:
        cls = "share_fell"
    return {"class": cls, "subnet_part": round(subnet_part, 3),
            "stopped_share_of_lost_support": round(stopped / lost, 3) if lost else None,
            "support_ratio": round(total_now / total_before, 4) if total_before else None,
            "share_ratio": round(share_ratio, 4) if share_ratio is not None else None}


def evaluate(store: Store, netuid: int, start: int | None = None, end: int | None = None,
             drop_pct: float = DROP_PCT) -> dict[str, Any]:
    """Every drop event on one subnet, with the analysis's answer and the reference."""
    blocks = store.blocks(netuid, start, end)
    wblocks = set(store.weight_blocks(netuid, start, end))
    keep = _blocks(CHANGE_WINDOW_HOURS + BASELINE_HOURS) + 200
    hist: deque[SubnetSnapshot] = deque()
    maps: dict[int, dict[str, Any]] = {}  # block -> {hotkey: record}, for the window only
    in_drop: set[tuple[str, int]] = set()
    events: list[dict[str, Any]] = []
    for b in blocks:
        snap = store.load(netuid, b)
        if snap is None:
            continue
        while hist and hist[0].block < b - keep:
            maps.pop(hist.popleft().block, None)
        end_b = b - _blocks(CHANGE_WINDOW_HOURS)
        base = [s for s in hist if end_b - _blocks(BASELINE_HOURS) <= s.block <= end_b]
        if base:
            for n in snap.neurons:
                if n.validator_permit:
                    continue
                key = (n.hotkey, n.block_at_registration)
                own = [r for r in (maps[s.block].get(n.hotkey) for s in base)
                       if r is not None and r.block_at_registration == n.block_at_registration
                       and r.uid == n.uid]
                med = statistics.median(r.emission_rao for r in own) if own else 0
                dropped = med > 0 and (n.emission_rao - med) / med * 100 <= -drop_pct
                if not dropped:
                    in_drop.discard(key)
                    continue
                if key in in_drop:
                    continue
                in_drop.add(key)
                if b not in wblocks:
                    continue
                wbase = [s for s in base if s.block in wblocks]
                if not wbase:
                    continue
                ref = reference(snap, store.load_weights(netuid, b),
                                [(s, store.load_weights(netuid, s.block)) for s in wbase],
                                n.hotkey)
                if ref is None:
                    continue
                d = diagnose(snap, n.hotkey, list(hist))
                codes = [c.code for c in d.causes]
                first_drop = next((c for c in codes if c in DROP_CODES), None)
                events.append({
                    "netuid": netuid, "block": b, "hotkey": n.hotkey, "uid": n.uid,
                    "own_change_pct": round(d.own_change_pct, 1) if d.own_change_pct
                    is not None else None,
                    "causes": codes, "top": codes[0] if codes else None,
                    "answer": DROP_CODES.get(first_drop) if first_drop else None,
                    "reference": ref["class"], "detail": ref,
                })
        hist.append(snap)
        maps[b] = {x.hotkey: x for x in snap.neurons}
    return {"netuid": netuid, "events": events, "summary": summarise(events)}


def _rate(n: int, d: int) -> float | None:
    return round(n / d, 3) if d else None


def summarise(events: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(events)
    answered = [e for e in events if e["answer"]]
    right = [e for e in answered if e["answer"] == e["reference"]]
    ref_counts = Counter(e["reference"] for e in events)
    majority, maj_n = (ref_counts.most_common(1)[0] if ref_counts else (None, 0))
    confusion = {r: {a: 0 for a in (*CLASSES, "none")} for r in CLASSES}
    for e in events:
        confusion[e["reference"]][e["answer"] or "none"] += 1
    per_class = {}
    for c in CLASSES:
        said = [e for e in answered if e["answer"] == c]
        truth = [e for e in events if e["reference"] == c]
        per_class[c] = {
            "reference_events": len(truth),
            "named": len(said),
            "precision": _rate(sum(e["reference"] == c for e in said), len(said)),
            "recall": _rate(sum(e["answer"] == c for e in truth), len(truth)),
        }
    pairs = [(e["detail"]["support_ratio"], e["detail"]["share_ratio"]) for e in events
             if e["detail"].get("support_ratio") and e["detail"].get("share_ratio")]
    tracks = None
    if len(pairs) >= 3:
        xs = [math.log(a) for a, _ in pairs]
        ys = [math.log(b) for _, b in pairs]
        try:
            tracks = round(statistics.correlation(xs, ys), 3)
        except statistics.StatisticsError:
            tracks = None
    return {
        "events": n,
        "answered": len(answered),
        "coverage": _rate(len(answered), n),
        "right_when_answered": _rate(len(right), len(answered)),
        "right_of_all": _rate(len(right), n),
        "eviction_cause_listed_first": _rate(
            sum(e["top"] == "LOWEST_EMISSION_NOT_IMMUNE" for e in events), n),
        "majority_reference": majority,
        "majority_baseline": _rate(maj_n, n),
        "reference_counts": dict(ref_counts),
        "per_class": per_class,
        "confusion": confusion,
        "support_tracks_share": tracks,
        "method": METHOD,
    }
