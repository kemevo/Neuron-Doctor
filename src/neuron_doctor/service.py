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
    risk = eviction_risk(h)
    targets = []
    if risk["level"] in ("critical", "warn") and snap.by_hotkey(hotkey) is not None:
        rate = store.registrations_per_day(netuid, snap.block)
        targets = simulate(snap, hotkey, rate, emission_changes=(0.0,), rate_changes=(0.0,),
                           safe_ranks=(5, 10, 20)).targets
    return {
        "netuid": netuid,
        "hotkey": hotkey,
        "data": _freshness(snap),
        "registered": snap.by_hotkey(hotkey) is not None,
        "role": h.role,
        "uid": h.uid,
        "score": h.score,
        "operational_score": operational_score(h),
        "eviction_risk": risk,
        "worst": h.worst,
        "headline": d.headline,
        "metrics": h.metrics,
        "findings": [asdict(f) for f in h.findings],
        "causes": [{**asdict(c), "confidence": c.confidence} for c in d.causes],
        "actions": recommended_actions(d, risk, targets),
        "own_change_pct": d.own_change_pct,
        "subnet_change_pct": d.subnet_change_pct,
    }


# Causes that explain why a neuron earns too little (and so sits in the line).
EARNING_CAUSES = {"VALIDATORS_NOT_WEIGHTING", "AXON_NOT_SERVED", "OUTPERFORMED",
                  "VALIDATOR_NOT_SETTING_WEIGHTS", "WEIGHTS_OFF_CONSENSUS"}

# Findings about the eviction line, not about how the neuron runs.
LINE_CODES = {"EVICTION_RISK", "IMMUNITY_ENDING"}


def operational_score(h) -> int:
    """Health of the neuron itself: the score without eviction-line findings.

    A miner can run correctly and still be next in line, because the line is
    decided by emission relative to everyone else. The overall ``score`` mixes
    both; this one leaves the line out so the two can be shown apart.
    """
    from .health import SCORE_PENALTY

    return max(0, 100 - sum(SCORE_PENALTY[f.severity] for f in h.findings
                            if f.code not in LINE_CODES))


def eviction_risk(h) -> dict[str, Any]:
    """Where the neuron stands in the eviction line, as one level.

    critical / warn: an eviction warning is open with that severity;
    watch: in the first tenth of the line without a warning;
    low: further back; immune: still protected; none: not registered.
    """
    m = h.metrics or {}
    f = next((f for f in h.findings if f.code == "EVICTION_RISK"), None)
    rank, cands = m.get("eviction_rank"), m.get("eviction_candidates")
    if h.uid is None:
        level = "none"
    elif f is not None:
        level = f.severity if f.severity in ("critical", "warn") else "watch"
    elif not rank:
        level = "immune"
    elif cands and rank <= max(3, cands // 10):
        level = "watch"
    else:
        level = "low"
    return {"level": level, "rank": rank, "candidates": cands,
            "eta_hours": m.get("eviction_eta_hours"),
            "reason": f.title if f is not None else None}


def recommended_actions(d, risk: dict, targets) -> list[dict[str, Any]]:
    """One ordered list of what to do, joining the causes and the eviction line.

    Each cause keeps its own fix; this puts them in order and explains how
    they relate, so "nothing to fix on your side" and "raise emission" are not
    read as contradicting each other.
    """
    actions: list[dict[str, Any]] = []
    codes = {c.code for c in d.causes}
    if risk["level"] in ("critical", "warn"):
        where = f"number {risk['rank']} of {risk['candidates']} in the eviction line"
        if risk.get("eta_hours") is not None:
            where += f", about {risk['eta_hours']} h at the recent registration rate"
        open_t = [t for t in targets if not t.already and t.change_pct is not None]
        if open_t and len({round(t.change_pct, 1) for t in open_t}) == 1:
            # Emissions near the front are often almost equal: one step clears them all.
            steps = [f"emission +{max(open_t[0].change_pct, 0.1):.1f}% would put it outside "
                     f"the first {max(t.places for t in open_t)}"]
        else:
            steps = [f"outside the first {t.places}: emission +{max(t.change_pct, 0.1):.1f}%"
                     for t in open_t]
        zero = [t.places for t in targets if not t.already and t.change_pct is None
                and t.emission_rao is not None]
        text = (f"It is {where}. The line is ordered by emission, so earning more is what "
                "moves it back.")
        if steps:
            text += " With everyone else unchanged: " + "; ".join(steps) + "."
        elif zero:
            text += (f" It earns nothing now; any emission above zero would put it outside the "
                     f"first {max(zero)}, with everyone else unchanged.")
        if codes & EARNING_CAUSES:
            text += " The causes below are why it earns too little."
        actions.append({"priority": len(actions) + 1, "kind": "eviction",
                        "severity": risk["level"],
                        "title": "Get out of the front of the eviction line",
                        "text": text})
    for c in d.causes:
        if c.code in ("LOWEST_EMISSION_NOT_IMMUNE",):
            continue  # covered by the eviction action above
        if c.code == "REREGISTERED":
            actions.append({"priority": len(actions) + 1, "kind": "context", "severity": "info",
                            "title": c.title,
                            "text": "This hotkey was evicted before and registered again, so only "
                                    "history since the new registration counts for it. If the "
                                    "earlier eviction had a cause, check it is fixed."})
            continue
        if c.code == "SUBNET_WIDE_DROP":
            text = ("The recent emission drop is subnet-wide, so there is no sign of a fault "
                    "in this miner from it.")
            if risk["level"] in ("critical", "warn"):
                text += " The eviction risk above still holds: it depends on emission compared " \
                        "with the other neurons, not on the drop itself."
            actions.append({"priority": len(actions) + 1, "kind": "context", "severity": "info",
                            "title": c.title, "text": text})
            continue
        actions.append({"priority": len(actions) + 1, "kind": "fix",
                        "severity": "critical" if c.confidence == "high" else "warn",
                        "title": c.title, "text": c.fix, "code": c.code})
    if not actions and not codes:
        actions.append({"priority": 1, "kind": "none", "severity": "ok",
                        "title": "Nothing needs action",
                        "text": "No cause stands out in the recorded data."})
    return actions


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
    """One real miner per eviction state (healthy, at risk, critical), live.

    Lets a visitor try the diagnosis without knowing a hotkey. Picks come from
    the latest snapshots and are matched on the eviction warning itself:
    critical = a critical eviction warning; at risk = an eviction warning that
    is not critical; healthy = no finding at all and far back in the line.
    Only miners (no validator permit) are picked. A state with no match on any
    recorded subnet is None, and the front end falls back to the recorded
    incident, labelled as recorded.
    """
    from .health import check

    picks: dict[str, Any] = {"healthy": None, "at_risk": None, "critical": None}

    def entry(snap, n, report):
        m = report.metrics
        risk = eviction_risk(report)
        return {"netuid": snap.netuid, "name": snap.name, "hotkey": n.hotkey, "uid": n.uid,
                "role": "miner", "score": report.score, "worst": report.worst,
                "operational_score": operational_score(report), "eviction_risk": risk["level"],
                "rank": m.get("eviction_rank"), "candidates": m.get("eviction_candidates"),
                "eta_hours": m.get("eviction_eta_hours"), "live": True, **_freshness(snap)}

    for netuid in store.netuids():
        snap = store.latest(netuid)
        if snap is None or not snap.is_full:
            continue
        rate = store.registrations_per_day(netuid, snap.block)
        order = [n for n in eviction_order(snap) if not n.validator_permit]

        def first(cands, test, snap=snap, order=order, rate=rate):
            for n in cands:
                r = check(snap, n.hotkey, order=order, rate=rate)
                if test(r):
                    return entry(snap, n, r)
            return None

        if picks["critical"] is None:
            picks["critical"] = first(order[:3], lambda r: eviction_risk(r)["level"] == "critical")
        if picks["at_risk"] is None:
            picks["at_risk"] = first(order[1:25], lambda r: eviction_risk(r)["level"] == "warn")
        if picks["healthy"] is None:
            back = order[len(order) // 2:]
            back = sorted(back, key=lambda n: -n.emission_rao)[:25]
            picks["healthy"] = first(back, lambda r: not r.findings
                                     and eviction_risk(r)["level"] == "low")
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
    snaps, places = store.timeline_snapshots(netuid, hotkey, start, head.block)
    return {"netuid": netuid, "hotkey": hotkey,
            "events": [asdict(e) for e in build_timeline(snaps, hotkey, places)]}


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
