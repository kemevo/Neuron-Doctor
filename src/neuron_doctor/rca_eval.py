"""Does a named cause hold up in data the diagnosis never saw?

An *event* is the first snapshot where a miner's emission is at least 30% below
its own median a day earlier (the change root cause analysis reports), with the
same registration. Each event is diagnosed exactly as the site would have
diagnosed it then, from the history up to that block, and only events where the
diagnosis had the incoming-weight data it relies on (now and a day earlier) are
used.

The check uses only the snapshots *after* the event, up to ``FUTURE_HOURS``:
each cause implies something about what comes next, and later data either
shows it, contradicts it, or cannot tell. Diagnosis and check never share a
snapshot, so the check is not the same data read twice. It is still not the
operator's own account of what went wrong.

* **The whole subnet dropped**: the miner's share of the subnet's miner emission
  should hold. Holds if the median share later is at least 80% of its share
  before the drop; contradicted below 50%.
* **Validators stopped weighting it** (also: axon not published): earnings
  should stay down while validators stay away. Contradicted if earnings are back
  to 80% of before for three snapshots while fewer than half the validators
  weight it; holds if for three snapshots both stay low.
* **Other miners score higher**: the validators should stay and the share stay
  lower. Contradicted if fewer than half the validators weight it later (they
  left: a different cause); holds if at least 80% of them stay and the share
  stays below 80% of before.

Anything else, including too few later snapshots or a miner evicted before
three, is "cannot tell".
"""

from __future__ import annotations

import statistics
from collections import Counter, deque
from typing import Any

from .models import BLOCK_SECONDS, SubnetSnapshot
from .rca import BASELINE_HOURS, CHANGE_WINDOW_HOURS, diagnose
from .store import Store

DROP_PCT = 30.0
FUTURE_HOURS = 12.0
MIN_LATER = 3
DROP_CODES = {
    "SUBNET_WIDE_DROP": "subnet",
    "VALIDATORS_NOT_WEIGHTING": "validators_stopped",
    "AXON_NOT_SERVED": "validators_stopped",
    "OUTPERFORMED": "share_fell",
}
CLASSES = ("subnet", "validators_stopped", "share_fell")
VERDICTS = ("holds", "contradicted", "cannot_tell")


def _blocks(hours: float) -> int:
    return int(hours * 3600 / BLOCK_SECONDS)


def _miner_total(s: SubnetSnapshot) -> float:
    return float(sum(n.emission_rao for n in s.neurons if not n.validator_permit))


def _run(flags: list[bool], k: int = MIN_LATER) -> bool:
    n = 0
    for f in flags:
        n = n + 1 if f else 0
        if n >= k:
            return True
    return False


def verdict(answer: str, before: dict[str, float], later: list[dict[str, Any]]) -> str:
    """What the snapshots after an event say about the named cause."""
    if len(later) < MIN_LATER:
        return "cannot_tell"
    e0, c0, s0 = before["emission"], before["validators"], before["share"]
    if answer == "subnet":
        if s0 <= 0:
            return "cannot_tell"
        ratio = statistics.median(x["share"] for x in later) / s0
        return "holds" if ratio >= 0.8 else "contradicted" if ratio < 0.5 else "cannot_tell"
    if answer == "validators_stopped":
        if e0 <= 0 or c0 <= 0:
            return "cannot_tell"
        back = [x["emission"] >= 0.8 * e0 and x["validators"] < 0.5 * c0 for x in later]
        down = [x["emission"] < 0.5 * e0 and x["validators"] < 0.5 * c0 for x in later]
        return "contradicted" if _run(back) else "holds" if _run(down) else "cannot_tell"
    if answer == "share_fell":
        if c0 <= 0 or s0 <= 0:
            return "cannot_tell"
        count = statistics.median(x["validators"] for x in later)
        share = statistics.median(x["share"] for x in later)
        if count < 0.5 * c0:
            return "contradicted"
        return "holds" if count >= 0.8 * c0 and share < 0.8 * s0 else "cannot_tell"
    return "cannot_tell"


def evaluate(store: Store, netuid: int, start: int | None = None, end: int | None = None,
             drop_pct: float = DROP_PCT, future_hours: float = FUTURE_HOURS) -> dict[str, Any]:
    """Every drop event on one subnet: the diagnosis then, and what came after."""
    keep = _blocks(CHANGE_WINDOW_HOURS + BASELINE_HOURS) + 200
    horizon = _blocks(future_hours)
    hist: deque[SubnetSnapshot] = deque()
    maps: dict[int, dict[str, Any]] = {}
    totals: dict[int, float] = {}
    in_drop: set[tuple[str, int]] = set()
    open_events: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    skipped = Counter()
    for b in store.blocks(netuid, start, end):
        snap = store.load(netuid, b)
        if snap is None:
            continue
        total = _miner_total(snap)
        here = {x.hotkey: x for x in snap.neurons}
        # Later data for events still open: only snapshots after their block.
        for ev in list(open_events):
            if b > ev["block"] + horizon:
                open_events.remove(ev)
                continue
            r = here.get(ev["hotkey"])
            if r is None or r.block_at_registration != ev["registered_at_block"]:
                ev["gone_at"] = b
                open_events.remove(ev)
                continue
            ev["later"].append({"block": b, "emission": float(r.emission_rao),
                                "validators": r.w_in_count or 0,
                                "share": r.emission_rao / total if total else 0.0,
                                "axon": r.axon is not None})
        while hist and hist[0].block < b - keep:
            gone = hist.popleft().block
            maps.pop(gone, None)
            totals.pop(gone, None)
        end_b = b - _blocks(CHANGE_WINDOW_HOURS)
        base = [s for s in hist if end_b - _blocks(BASELINE_HOURS) <= s.block <= end_b]
        if base:
            for n in snap.neurons:
                if n.validator_permit:
                    continue
                key = (n.hotkey, n.block_at_registration)
                own = [(s.block, r) for s in base
                       if (r := maps[s.block].get(n.hotkey)) is not None
                       and r.block_at_registration == n.block_at_registration and r.uid == n.uid]
                med = statistics.median(r.emission_rao for _b, r in own) if own else 0
                if not (med > 0 and (n.emission_rao - med) / med * 100 <= -drop_pct):
                    in_drop.discard(key)
                    continue
                if key in in_drop:
                    continue
                in_drop.add(key)
                if n.w_in_count is None or any(r.w_in_count is None for _b, r in own):
                    skipped["no_weight_data_for_the_diagnosis"] += 1
                    continue
                d = diagnose(snap, n.hotkey, list(hist))
                codes = [c.code for c in d.causes]
                first = next((c for c in codes if c in DROP_CODES), None)
                ev = {
                    "netuid": netuid, "block": b, "hotkey": n.hotkey, "uid": n.uid,
                    "registered_at_block": n.block_at_registration,
                    "own_change_pct": round(d.own_change_pct, 1)
                    if d.own_change_pct is not None else None,
                    "causes": codes, "top": codes[0] if codes else None,
                    "answer": DROP_CODES.get(first) if first else None,
                    "before": {
                        "emission": float(med),
                        "validators": statistics.median(r.w_in_count for _b, r in own),
                        "share": statistics.median(
                            r.emission_rao / totals[bb] if totals.get(bb) else 0.0
                            for bb, r in own),
                    },
                    "later": [], "gone_at": None,
                }
                events.append(ev)
                open_events.append(ev)
        hist.append(snap)
        maps[b] = here
        totals[b] = total
    last = store.latest_block(netuid)
    for ev in events:
        complete = ev["gone_at"] is not None or (last is not None
                                                 and last >= ev["block"] + horizon)
        ev["window_complete"] = complete
        ev["verdict"] = verdict(ev["answer"], ev["before"], ev["later"]) if ev["answer"] \
            else None
        ev["later_snapshots"] = len(ev["later"])
    done = [e for e in events if e["window_complete"]]
    return {"netuid": netuid, "events": done, "pending": len(events) - len(done),
            "skipped": dict(skipped), "summary": summarise(done)}


def summarise(events: list[dict[str, Any]]) -> dict[str, Any]:
    per = {c: {v: 0 for v in VERDICTS} | {"named": 0} for c in CLASSES}
    for e in events:
        if e["answer"]:
            per[e["answer"]]["named"] += 1
            per[e["answer"]][e["verdict"]] += 1
    named = sum(p["named"] for p in per.values())
    held = sum(p["holds"] for p in per.values())
    contra = sum(p["contradicted"] for p in per.values())
    return {
        "events": len(events),
        "named": named,
        "no_cause_named": len(events) - named,
        "holds": held,
        "contradicted": contra,
        "cannot_tell": named - held - contra,
        "holds_of_checkable": round(held / (held + contra), 3) if held + contra else None,
        "eviction_cause_listed_first": sum(e["top"] == "LOWEST_EMISSION_NOT_IMMUNE"
                                           for e in events),
        "per_cause": per,
        "future_hours": FUTURE_HOURS,
    }
