"""One diagnosis engine for every front end (CLI, web API, MCP, Telegram).

Each function reads recorded data from a ``Store`` and returns plain
JSON-ready dicts, so the CLI, the web API and the MCP server cannot drift
apart. Nothing here calls the chain: answers come from what the collector
recorded, with the block and time they are about.
"""

from __future__ import annotations

import time
from dataclasses import asdict
from typing import Any

from .models import BLOCK_SECONDS
from .rca import diagnose
from .risk import eviction_order, immunity_left
from .simulate import simulate
from .store import Store
from .timeline import build_timeline
from .xray import xray

HISTORY_BLOCKS = 2 * 7200
SAMPLE_BLOCKS = 600


def _freshness(snap) -> dict[str, Any]:
    return {
        "block": snap.block,
        "collected_at": snap.collected_at,
        "age_minutes": round((time.time() - snap.collected_at) / 60, 1),
        "source": snap.source,
    }


def subnets(store: Store) -> list[dict[str, Any]]:
    """Subnets with recorded data, and how fresh it is."""
    out = []
    for n in store.netuids():
        snap = store.latest(n)
        if snap is None:
            continue
        out.append({"netuid": n, "name": snap.name, "neurons": len(snap.neurons),
                    "full": snap.is_full, **_freshness(snap)})
    return out


def find_hotkey(store: Store, hotkey: str) -> list[dict[str, Any]]:
    """Recorded subnets where this hotkey is registered in the latest snapshot."""
    out = []
    for n in store.netuids():
        snap = store.latest(n)
        if snap is None:
            continue
        me = snap.by_hotkey(hotkey)
        if me is not None:
            out.append({"netuid": n, "uid": me.uid,
                        "role": "validator" if me.validator_permit else "miner"})
    return out


def diagnosis(store: Store, netuid: int, hotkey: str, block: int | None = None
              ) -> dict[str, Any]:
    """Health, eviction risk and likely causes for one hotkey, with evidence."""
    snap = store.latest(netuid, at_or_before=block)
    if snap is None:
        return {"error": f"no recorded data for subnet {netuid}"}
    history = store.sample(netuid, snap.block - HISTORY_BLOCKS, snap.block, SAMPLE_BLOCKS)
    d = diagnose(snap, hotkey, history)
    h = d.health
    return {
        "netuid": netuid,
        "hotkey": hotkey,
        "data": _freshness(snap),
        "registered": snap.by_hotkey(hotkey) is not None,
        "role": h.role,
        "uid": h.uid,
        "score": h.score,
        "worst": h.worst,
        "headline": d.headline,
        "metrics": h.metrics,
        "findings": [asdict(f) for f in h.findings],
        "causes": [{**asdict(c), "confidence": c.confidence} for c in d.causes],
        "own_change_pct": d.own_change_pct,
        "subnet_change_pct": d.subnet_change_pct,
    }


def eviction_line(store: Store, netuid: int, top: int = 10) -> dict[str, Any]:
    """The neurons next in line to be evicted on a subnet."""
    snap = store.latest(netuid)
    if snap is None:
        return {"error": f"no recorded data for subnet {netuid}"}
    order = eviction_order(snap)
    rate = store.registrations_per_day(netuid, snap.block)
    return {
        "netuid": netuid,
        "data": _freshness(snap),
        "full": snap.is_full,
        "registrations_per_day": round(rate, 2),
        "candidates": len(order),
        "line": [
            {"place": i + 1, "uid": n.uid, "hotkey": n.hotkey,
             "emission_alpha": n.emission_rao / 1e9,
             "registered_days_ago": round((snap.block - n.block_at_registration)
                                          * BLOCK_SECONDS / 86400, 1),
             "eta_hours": round((i + 1) / rate * 24, 2) if rate > 0 and snap.is_full else None}
            for i, n in enumerate(order[:top])
        ],
        "immunity_ending": [
            {"uid": n.uid, "hotkey": n.hotkey,
             "hours_left": round(immunity_left(n, snap) * BLOCK_SECONDS / 3600, 1)}
            for n in sorted(snap.neurons, key=lambda n: immunity_left(n, snap))
            if 0 < immunity_left(n, snap) <= 7200
        ][:top],
    }


def examples(store: Store) -> dict[str, Any]:
    """One real miner per state (healthy, at risk, critical) from the latest snapshots.

    Lets a visitor try the diagnosis without knowing a hotkey. Every pick is a
    live registered miner; a state with no match on any recorded subnet is None.
    """
    from .health import check

    picks: dict[str, Any] = {"healthy": None, "at_risk": None, "critical": None}

    def entry(snap, n, report, rate):
        m = report.metrics
        return {"netuid": snap.netuid, "name": snap.name, "hotkey": n.hotkey, "uid": n.uid,
                "score": report.score, "worst": report.worst,
                "rank": m.get("eviction_rank"), "candidates": m.get("eviction_candidates"),
                "eta_hours": m.get("eviction_eta_hours"), **_freshness(snap)}

    for netuid in store.netuids():
        snap = store.latest(netuid)
        if snap is None or not snap.is_full:
            continue
        rate = store.registrations_per_day(netuid, snap.block)
        order = eviction_order(snap)

        def first(cands, test, snap=snap, order=order, rate=rate):
            for n in cands:
                r = check(snap, n.hotkey, order=order, rate=rate)
                if test(r):
                    return entry(snap, n, r, rate)
            return None

        if picks["critical"] is None:
            picks["critical"] = first(order[:3], lambda r: r.worst == "critical")
        if picks["at_risk"] is None:
            picks["at_risk"] = first(order[4:25], lambda r: r.worst != "ok")
        if picks["healthy"] is None:
            miners = sorted((n for n in snap.neurons if not n.validator_permit
                             and n.w_in_count > 0), key=lambda n: -n.emission_rao)
            mid = miners[len(miners) // 4:] or miners
            picks["healthy"] = first(mid[:25], lambda r: r.worst == "ok")
        if all(picks.values()):
            break
    return picks


def survival(store: Store, netuid: int, hotkey: str, changes: tuple[float, ...] = ()
             ) -> dict[str, Any]:
    from .simulate import DEFAULT_EMISSION_CHANGES

    snap = store.latest(netuid)
    if snap is None:
        return {"error": f"no recorded data for subnet {netuid}"}
    rate = store.registrations_per_day(netuid, snap.block)
    emission_changes = tuple(sorted({0.0, *DEFAULT_EMISSION_CHANGES, *changes}))
    return {"data": _freshness(snap),
            **asdict(simulate(snap, hotkey, rate, emission_changes=emission_changes))}


def validator_xray(store: Store, netuid: int, hotkey: str, window_hours: float = 24.0
                   ) -> dict[str, Any]:
    x = xray(store, netuid, hotkey, window_blocks=int(window_hours * 3600 / BLOCK_SECONDS))
    return {**asdict(x), "headline": x.headline()}


def timeline(store: Store, netuid: int, hotkey: str, days: float = 7.0) -> dict[str, Any]:
    head = store.latest(netuid)
    if head is None:
        return {"error": f"no recorded data for subnet {netuid}"}
    start = head.block - int(days * 86400 / BLOCK_SECONDS)
    snaps = store.sample(netuid, start, head.block, 100)
    return {"netuid": netuid, "hotkey": hotkey,
            "events": [asdict(e) for e in build_timeline(snaps, hotkey)]}


def incident_frames(snapshots, hotkey: str, notes: dict | None = None) -> dict[str, Any]:
    """Frame-by-frame view of one hotkey for the interactive replay.

    Each frame is what the tool saw at that snapshot (place in line, time left,
    health, emission, validators weighting it); ``alerts`` are what the alert
    engine would have sent, replayed over the same snapshots.
    """
    from collections import deque

    from .health import check
    from .replay import HISTORY_WINDOW, _rate, replay

    snaps = list(snapshots)
    res = replay(iter(snaps), hotkeys={hotkey})
    alerts = [
        {"block": a.block, "at": a.at, "kind": a.kind, "severity": a.severity, "code": a.code,
         "title": a.title}
        for a in res.alerts if a.hotkey == hotkey
    ]
    frames = []
    window: deque = deque()
    recent: deque = deque(maxlen=2)
    for snap in snaps:
        window.append((snap.block, {(n.uid, n.block_at_registration) for n in snap.neurons}))
        while window and window[0][0] < snap.block - HISTORY_WINDOW:
            window.popleft()
        recent.append(snap)
        rate = _rate(window, snap.block)
        me = snap.by_hotkey(hotkey)
        if me is None and frames and not frames[-1]["registered"]:
            continue  # one frame after it is gone is enough
        report = check(snap, hotkey, rate=rate, history=list(recent))
        m = report.metrics
        frames.append({
            "block": snap.block,
            "at": snap.collected_at,
            "registered": me is not None,
            "score": report.score,
            "rank": m.get("eviction_rank"),
            "candidates": m.get("eviction_candidates"),
            "eta_hours": m.get("eviction_eta_hours"),
            "immunity_hours": round(m.get("immunity_blocks_left", 0) * BLOCK_SECONDS / 3600, 2)
            if me is not None else None,
            "emission_alpha": me.emission_rao / 1e9 if me else None,
            "incentive": me.incentive if me else None,
            "validators_weighting": me.w_in_count if me else None,
            "findings": [f.code for f in report.findings],
        })
    gone = next((f for f in frames if not f["registered"]), None)
    first_warning = next((a for a in alerts if a["code"] == "EVICTION_RISK"
                          and a["kind"] in ("open", "escalate")), None)
    first_problem = next((a for a in alerts if a["kind"] == "open"
                          and a["code"] != "NOT_REGISTERED"), None)
    summary = {}
    if gone:
        last = max((f for f in frames if f["registered"]), key=lambda f: f["block"])
        if first_warning:
            summary["warning_lead_hours"] = [
                round((last["at"] - first_warning["at"]) / 3600, 1),
                round((gone["at"] - first_warning["at"]) / 3600, 1)]
        if first_problem:
            summary["first_problem"] = first_problem["code"]
            summary["first_problem_lead_hours"] = round(
                (gone["at"] - first_problem["at"]) / 3600, 1)
    return {"netuid": snaps[0].netuid if snaps else None, "hotkey": hotkey,
            "notes": notes or {}, "frames": frames, "alerts": alerts, "summary": summary}
