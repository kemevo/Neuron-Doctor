"""One diagnosis engine for every front end (CLI, web API, MCP, Telegram).

Each function reads recorded data from a ``Store`` and returns plain
JSON-ready dicts, so the CLI, the web API and the MCP server cannot drift
apart. Nothing here calls the chain: answers come from what the collector
recorded, with the block and time they are about.
"""

from __future__ import annotations

import statistics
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


DEFAULT_INTERVAL_BLOCKS = 100  # the collector's default: a snapshot every ~20 minutes
DELAYED_INTERVALS = 2.5  # later than this many intervals: delayed
STALE_INTERVALS = 6.0  # later than this: stale (2 hours at the default interval)


def data_status(age_minutes: float, interval_minutes: float) -> str:
    """fresh, delayed or stale, measured in the collector's own snapshot interval."""
    if age_minutes <= DELAYED_INTERVALS * interval_minutes:
        return "fresh"
    if age_minutes <= STALE_INTERVALS * interval_minutes:
        return "delayed"
    return "stale"


def _interval_blocks(store: Store | None, snap) -> int:
    """The collector's interval for this subnet, from the gaps between recent snapshots."""
    if store is None:
        return DEFAULT_INTERVAL_BLOCKS
    blocks = store.blocks(snap.netuid, snap.block - 20 * DEFAULT_INTERVAL_BLOCKS, snap.block)
    gaps = [b - a for a, b in zip(blocks, blocks[1:], strict=False) if b > a]
    return int(statistics.median(gaps)) if gaps else DEFAULT_INTERVAL_BLOCKS


def _freshness(snap, store: Store | None = None) -> dict[str, Any]:
    age = round((time.time() - snap.collected_at) / 60, 1)
    interval = _interval_blocks(store, snap)
    interval_min = interval * BLOCK_SECONDS / 60
    status = data_status(age, interval_min)
    return {
        "block": snap.block,
        "collected_at": snap.collected_at,
        "age_minutes": age,
        "source": snap.source,
        "interval_minutes": round(interval_min, 1),
        "status": status,
        # True when the data is too old for an ETA or a place in line to be trusted.
        "stale": status == "stale",
    }


def overall_status(subs: list[dict[str, Any]]) -> str:
    """operational / delayed / degraded / offline / unknown over all subnets."""
    if not subs:
        return "unknown"
    states = [s["status"] for s in subs]
    if all(x == "fresh" for x in states):
        return "operational"
    if all(x == "stale" for x in states):
        return "offline"
    if any(x == "stale" for x in states):
        return "degraded"
    return "delayed"


def _coverage(store: Store, snap) -> float | None:
    """Share of the expected snapshots recorded over the last day."""
    interval = _interval_blocks(store, snap)
    day = int(86400 / BLOCK_SECONDS)
    got = len(store.blocks(snap.netuid, snap.block - day + 1, snap.block))
    expected = max(1, day // interval)
    return round(min(1.0, got / expected), 3)


def subnets(store: Store) -> list[dict[str, Any]]:
    """Subnets with recorded data, and how fresh it is."""
    out = []
    for n in store.netuids():
        snap = store.latest(n)
        if snap is None:
            continue
        first = store.blocks(n)[:1]
        first_snap = store.load(n, first[0]) if first else None
        out.append({"netuid": n, "name": snap.name, "neurons": len(snap.neurons),
                    "full": snap.is_full, **_freshness(snap, store),
                    "coverage_24h": _coverage(store, snap),
                    "recorded_since": first_snap.collected_at if first_snap else None})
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


def _history(store: Store, snap) -> list:
    """The history the diagnosis page checks against, so every page gives the same answer."""
    past = store.sample(snap.netuid, snap.block - HISTORY_BLOCKS, snap.block, SAMPLE_BLOCKS)
    return sorted((h for h in past if h.block < snap.block), key=lambda h: h.block) + [snap]


def rule_changes(store: Store, netuid: int, days: float = 14.0) -> dict[str, Any]:
    """Changes to the subnet's watched settings, from consecutive recorded snapshots."""
    from . import params

    head = store.latest_block(netuid)
    if head is None:
        return {"error": f"no recorded data for subnet {netuid}"}
    metas = store.meta_snapshots(netuid, head - int(days * 86400 / BLOCK_SECONDS), head)
    found = params.changes(metas)
    for c in found:  # the impact needs the neurons of the snapshot with the new value
        full = store.load(netuid, c.block)
        if full is not None:
            c.impact, c.neurons_affected = params.impact(c.key, c.before, c.after, full)
    return {
        "netuid": netuid,
        "changes": [asdict(c) for c in reversed(found)],
        "checked": {"snapshots": len(metas),
                    "from_block": metas[0].block if metas else None, "to_block": head,
                    "from_at": metas[0].collected_at if metas else None},
        "watched": params.WATCHED,
    }


def lookup(store: Store, address: str) -> dict[str, Any]:
    """What a public address is on the recorded subnets: a hotkey, a coldkey, or both.

    Decided from the latest snapshots, not from the address format: the same
    SS58 address can be a hotkey on one subnet and a coldkey on another.
    """
    as_hotkey, as_coldkey = [], []
    for n in store.netuids():
        snap = store.latest(n)
        if snap is None:
            continue
        for nr in snap.neurons:
            role = "validator" if nr.validator_permit else "miner"
            if nr.hotkey == address:
                as_hotkey.append({"netuid": n, "uid": nr.uid, "role": role})
            if nr.coldkey == address:
                as_coldkey.append({"netuid": n, "uid": nr.uid, "hotkey": nr.hotkey, "role": role})
    return {"address": address, "as_hotkey": as_hotkey, "as_coldkey": as_coldkey,
            "kind": ("both" if as_hotkey and as_coldkey else "hotkey" if as_hotkey
                     else "coldkey" if as_coldkey else "unknown"),
            "subnets_searched": store.netuids()}


RISK_ORDER = {"critical": 0, "warn": 1, "watch": 2, "low": 3, "immune": 4, "evicted": 5,
              "not_registered": 6}


def warning_stages(store: Store, snap, hotkeys) -> dict[str, str]:
    """Preliminary or confirmed, for hotkeys with a (non-critical) eviction warning now.

    Confirmed when the snapshot before also had a warning for the same
    registration (the live rule's two readings); preliminary otherwise. Telegram
    gets confirmed and critical warnings; the web shows preliminary ones too.
    """
    from .health import check

    hotkeys = list(hotkeys)
    if not hotkeys:
        return {}
    prev = store.latest(snap.netuid, at_or_before=snap.block - 1)
    if prev is None:
        return {hk: "preliminary" for hk in hotkeys}
    order = eviction_order(prev)
    rate = store.registrations_per_day(snap.netuid, prev.block)
    out = {}
    for hk in hotkeys:
        now, then = snap.by_hotkey(hk), prev.by_hotkey(hk)
        if then is None or now is None or then.block_at_registration != now.block_at_registration:
            out[hk] = "preliminary"
            continue
        level = check(prev, hk, order=order, rate=rate).eviction_risk["level"]
        out[hk] = "confirmed" if level in ("warn", "critical") else "preliminary"
    return out


def _neuron_rows(store: Store, snap, neurons, data_status: str) -> list[dict[str, Any]]:
    """One light row per neuron (no root cause analysis), the same checks as the diagnosis."""
    from .health import check

    order = eviction_order(snap)
    rate = store.registrations_per_day(snap.netuid, snap.block)
    history = _history(store, snap)
    day = int(86400 / BLOCK_SECONDS)
    day_ago = store.latest(snap.netuid, at_or_before=snap.block - day)
    rows = []
    for nr in neurons:
        report = check(snap, nr.hotkey, order=order, rate=rate, history=history)
        risk = report.eviction_risk
        before = day_ago.by_hotkey(nr.hotkey) if day_ago is not None else None
        if before is not None and before.block_at_registration != nr.block_at_registration:
            before = None  # an earlier registration: not comparable
        change = ((nr.emission_rao - before.emission_rao) / before.emission_rao * 100
                  if before is not None and before.emission_rao else None)
        rows.append({
            "netuid": snap.netuid, "name": snap.name, "uid": nr.uid, "hotkey": nr.hotkey,
            "coldkey": nr.coldkey,
            "role": "validator" if nr.validator_permit else "miner",
            "operational_score": report.operational_score, "eviction_risk": risk["level"],
            "rank": risk["rank"], "candidates": risk["candidates"],
            "eta_hours": risk["eta_hours"],
            "immunity_hours": round(immunity_left(nr, snap) * BLOCK_SECONDS / 3600, 1),
            "registered_hours_ago": round((snap.block - nr.block_at_registration)
                                          * BLOCK_SECONDS / 3600, 1),
            "emission_alpha": nr.emission_rao / 1e9,
            "incentive": nr.incentive,
            "emission_change_pct_24h": round(change, 1) if change is not None else None,
            "validators_weighting": nr.w_in_count,
            "validators_weighting_24h_ago": before.w_in_count if before is not None else None,
            "axon_served": nr.axon is not None,
            "findings": [f.code for f in report.findings],
            "data_status": data_status,
        })
    stages = warning_stages(store, snap, [r["hotkey"] for r in rows
                                          if r["eviction_risk"] == "warn"])
    for r in rows:
        r["warning_stage"] = ("critical" if r["eviction_risk"] == "critical"
                              else stages.get(r["hotkey"]))
    return rows


def subnet_neurons(store: Store, netuid: int) -> dict[str, Any]:
    """Every neuron on the subnet as a light row, for the filterable table.

    Also the registrations that ended in the last day (seen a day ago, gone now).
    """
    snap = store.latest(netuid)
    if snap is None:
        return {"error": f"no recorded data for subnet {netuid}"}
    data = _freshness(snap, store)
    rows = _neuron_rows(store, snap, snap.neurons, data["status"])
    rows.sort(key=lambda r: (RISK_ORDER.get(r["eviction_risk"], 9), r["rank"] or 10**6, r["uid"]))
    day_ago = store.latest(netuid, at_or_before=snap.block - int(86400 / BLOCK_SECONDS))
    now = {(n.hotkey, n.block_at_registration) for n in snap.neurons}
    gone = ([{"uid": n.uid, "hotkey": n.hotkey, "registered_at_block": n.block_at_registration}
             for n in day_ago.neurons if (n.hotkey, n.block_at_registration) not in now]
            if day_ago is not None else [])
    return {"netuid": netuid, "name": snap.name, "data": data, "neurons": rows,
            "deregistered_last_day": gone,
            "history_from_block": day_ago.block if day_ago is not None else None}


COMPARE_FIELDS = ("operational_score", "rank", "eta_hours", "emission_alpha", "incentive",
                  "validators_weighting", "emission_change_pct_24h", "immunity_hours",
                  "registered_hours_ago")


def support_concentration(store: Store, snap, hotkey: str) -> dict[str, Any]:
    """Concentration of the stake-weighted validator support on one neuron, now."""
    from .xray import concentration

    me = snap.by_hotkey(hotkey)
    blocks = store.weight_blocks(snap.netuid, None, snap.block)
    if me is None or not blocks:
        return concentration([])
    stake = {n.hotkey: float(n.total_stake_rao) for n in snap.neurons}
    w = store.load_weights(snap.netuid, blocks[-1])
    out = concentration([row.get(me.uid, 0.0) * stake.get(vhk, 0.0)
                         for vhk, (_u, row) in w.items()])
    return {**out, "weights_block": blocks[-1]}


def _median_row(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not rows:
        return None
    out: dict[str, Any] = {"count": len(rows)}
    for f in COMPARE_FIELDS:
        xs = [r[f] for r in rows if r.get(f) is not None]
        out[f] = round(statistics.median(xs), 6) if xs else None
    return out


def compare(store: Store, netuid: int, a: str, b: str | None = None,
            table: dict[str, Any] | None = None) -> dict[str, Any]:
    """Two neurons side by side from the same snapshot, plus reference groups.

    The groups hold neurons of the same role on the same subnet: the median of
    all of them, of the top tenth by emission, and of the ten just outside the
    warning zone (the next in line after the last warned one).
    """
    table = table or subnet_neurons(store, netuid)
    if "error" in table:
        return table
    rows = {r["hotkey"]: r for r in table["neurons"]}
    if a not in rows:
        return {"error": f"{a} is not registered on subnet {netuid} in the latest snapshot"}
    if b is not None and b not in rows:
        return {"error": f"{b} is not registered on subnet {netuid} in the latest snapshot"}
    snap = store.latest(netuid)
    role = rows[a]["role"]
    peers = [r for r in table["neurons"] if r["role"] == role]
    by_emission = sorted(peers, key=lambda r: -r["emission_alpha"])
    top = by_emission[:max(1, len(peers) // 10)]
    safe = sorted((r for r in peers if r["eviction_risk"] not in ("critical", "warn")
                   and r["rank"] is not None), key=lambda r: r["rank"])[:10]

    def side(hk: str) -> dict[str, Any]:
        return {**rows[hk], "concentration": support_concentration(store, snap, hk)}

    out = {"netuid": netuid, "block": snap.block, "data": table["data"], "role": role,
           "a": side(a), "b": side(b) if b else None,
           "different_roles": bool(b and rows[b]["role"] != role),
           "groups": {"subnet_median": _median_row(peers), "top_10pct": _median_row(top),
                      "just_outside_warning_zone": _median_row(safe)},
           "fields": list(COMPARE_FIELDS)}
    return out


def portfolio(store: Store, coldkey: str) -> dict[str, Any]:
    """Every neuron this coldkey owns on the recorded subnets, most at risk first.

    One light check per neuron on the latest snapshot (no full root cause
    analysis): operational health, eviction risk, place, time left, immunity,
    emission now and about a day earlier, validators weighting it.
    """
    rows: list[dict[str, Any]] = []
    fresh: dict[int, dict[str, Any]] = {}
    for netuid in store.netuids():
        snap = store.latest(netuid)
        if snap is None:
            continue
        mine = [nr for nr in snap.neurons if nr.coldkey == coldkey]
        if not mine:
            continue
        fresh[netuid] = _freshness(snap, store)
        rows.extend(_neuron_rows(store, snap, mine, fresh[netuid]["status"]))
    rows.sort(key=lambda r: (RISK_ORDER.get(r["eviction_risk"], 9), r["rank"] or 10**6,
                             r["operational_score"]))
    count = {k: sum(1 for r in rows if r["eviction_risk"] == k) for k in RISK_ORDER}
    return {
        "coldkey": coldkey,
        "neurons": rows,
        "summary": {
            "neurons": len(rows), "subnets": len({r["netuid"] for r in rows}),
            "critical": count["critical"], "at_risk": count["warn"] + count["watch"],
            "healthy": count["low"] + count["immune"],
            "miners": sum(1 for r in rows if r["role"] == "miner"),
            "validators": sum(1 for r in rows if r["role"] == "validator"),
        },
        "data": fresh,
        "subnets_searched": store.netuids(),
        "note": "Only the subnets Neuron Doctor records are covered.",
    }


def diagnosis(store: Store, netuid: int, hotkey: str, block: int | None = None
              ) -> dict[str, Any]:
    """Health, eviction risk and likely causes for one hotkey, with evidence."""
    snap = store.latest(netuid, at_or_before=block)
    if snap is None:
        if block is not None:
            first = store.blocks(netuid)[:1]
            return {"error": f"no snapshot of subnet {netuid} at or before block {block}: "
                             + (f"the recording starts at block {first[0]}" if first
                                else "nothing is recorded for it"),
                    "missing_block": block}
        return {"error": f"no recorded data for subnet {netuid}"}
    history = store.sample(netuid, snap.block - HISTORY_BLOCKS, snap.block, SAMPLE_BLOCKS)
    if snap.by_hotkey(hotkey) is None:
        # Sampled history is coarse; add the exact last snapshot it was seen in and
        # the one after, so "last seen" and "gone by" are the real blocks.
        seen = store.last_seen(netuid, hotkey, snap.block)
        if seen is not None:
            have = {s.block for s in history}
            history = history + [s for b in seen if b is not None and b not in have
                                 for s in [store.load(netuid, b)] if s is not None]
            history.sort(key=lambda s: s.block)
    # The same registration rate as the subnet page, the simulator and the portfolio.
    d = diagnose(snap, hotkey, history, rate=store.registrations_per_day(netuid, snap.block))
    h = d.health
    risk = dict(eviction_risk(h))
    risk["stage"] = ("critical" if risk["level"] == "critical" else
                     warning_stages(store, snap, [hotkey]).get(hotkey)
                     if risk["level"] == "warn" else None)
    targets = []
    if risk["level"] in ("critical", "warn") and snap.by_hotkey(hotkey) is not None:
        rate = store.registrations_per_day(netuid, snap.block)
        targets = simulate(snap, hotkey, rate, emission_changes=(0.0,), rate_changes=(0.0,),
                           safe_ranks=(5, 10, 20)).targets
    return {
        "netuid": netuid,
        "hotkey": hotkey,
        "data": _freshness(snap, store),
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
        "context": [asdict(c) for c in d.context],
        "subnet_emission": d.subnet,
        "rca_version": d.rca_version,
        "actions": recommended_actions(d, risk, targets),
        "own_change_pct": d.own_change_pct,
        "subnet_change_pct": d.subnet_change_pct,
        "block": snap.block,
        "historical": ({"requested_block": block, "block": snap.block,
                        "collected_at": snap.collected_at}
                       if block is not None and snap.block != store.latest_block(netuid)
                       else None),
        "engine_commit": engine_commit(),
    }


def engine_commit() -> str | None:
    import os
    c = os.environ.get("NEURON_DOCTOR_COMMIT")
    return c if c and c != "unknown" else None


# Causes that explain why a neuron earns too little (and so sits in the line).
EARNING_CAUSES = {"VALIDATORS_NOT_WEIGHTING", "AXON_NOT_SERVED", "OUTPERFORMED",
                  "VALIDATOR_NOT_SETTING_WEIGHTS", "WEIGHTS_OFF_CONSENSUS"}



def operational_score(h) -> int:
    """See ``HealthReport.operational_score``."""
    return h.operational_score


def eviction_risk(h) -> dict[str, Any]:
    """See ``HealthReport.eviction_risk``."""
    return h.eviction_risk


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
        if c.code == "SUBNET_RULES_CHANGED":
            actions.append({"priority": len(actions) + 1, "kind": "context", "severity": "info",
                            "title": c.title, "text": c.fix})
            continue
        if c.code == "SUBNET_WIDE_DROP":
            text = ("The subnet's total miner emission fell and this miner's share of it held, "
                    "so the drop shows no sign of a fault in this miner.")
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
        "data": _freshness(snap, store),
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
                "eta_hours": m.get("eviction_eta_hours"), "live": True, **_freshness(snap, store)}

    for netuid in store.netuids():
        snap = store.latest(netuid)
        if snap is None or not snap.is_full:
            continue
        if _freshness(snap, store)["stale"]:
            continue  # old data is not shown as a live example
        rate = store.registrations_per_day(netuid, snap.block)
        # Rank against the whole eviction line, as the diagnosis does; only the picks
        # are limited to miners. Ranking against miners only made the home page say
        # "1 of 151" where the diagnosis of the same block said "1 of 158".
        line = eviction_order(snap)
        order = [n for n in line if not n.validator_permit]

        history = _history(store, snap)

        def first(cands, test, snap=snap, line=line, rate=rate, history=history):
            for n in cands:
                r = check(snap, n.hotkey, order=line, rate=rate, history=history)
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


def explore(store: Store, measured: set[int] | None = None) -> dict[str, Any]:
    """Real examples for every feature, for the Explore page.

    Adds to ``examples`` (healthy, at risk, critical): a miner a validator stopped
    weighting in the last day, a miner evicted in the last day with its last
    block, a coldkey with several hotkeys, and a miner whose eviction warning is
    an early (unconfirmed) one. Each pick says why it was picked; a pick with no
    match now is None. Subnets with an accuracy report are tried first.
    """
    out: dict[str, Any] = dict(examples(store))
    out.update({"validator_stopped": None, "evicted": None, "coldkey": None,
                "early_warning": None})
    day = int(86400 / BLOCK_SECONDS)
    nets = sorted(store.netuids(), key=lambda n: (n not in (measured or set()), n))
    for netuid in nets:
        snap = store.latest(netuid)
        if snap is None or _freshness(snap, store)["stale"]:
            continue
        base = {"netuid": netuid, "name": snap.name, "block": snap.block,
                "collected_at": snap.collected_at}
        if out["evicted"] is None:
            old = store.latest(netuid, at_or_before=snap.block - day)
            if old is not None:
                now = {n.hotkey for n in snap.neurons}
                for n in sorted(old.neurons, key=lambda n: n.uid):
                    if n.validator_permit or n.hotkey in now:
                        continue
                    seen = store.last_seen(netuid, n.hotkey, snap.block)
                    if seen:
                        out["evicted"] = {**base, "hotkey": n.hotkey, "uid": n.uid,
                                          "last_block": seen[0], "gone_by_block": seen[1],
                                          "why": "registered a day ago, gone now"}
                        break
        if out["validator_stopped"] is None:
            wb = store.weight_blocks(netuid)
            if len(wb) >= 2:
                now_b = wb[-1]
                then_b = max([b for b in wb if b <= now_b - day] or [wb[0]])
                now_w = store.load_weights(netuid, now_b)
                then_w = store.load_weights(netuid, then_b)
                snap_now, snap_then = store.load(netuid, now_b), store.load(netuid, then_b)
                best = None
                if snap_now and snap_then:
                    then_by_uid = {n.uid: n for n in snap_then.neurons}
                    for n in snap_now.neurons:
                        t = then_by_uid.get(n.uid)
                        if n.validator_permit or t is None or t.hotkey != n.hotkey \
                                or t.block_at_registration != n.block_at_registration:
                            continue
                        for vhk, (_vu, row_then) in then_w.items():
                            row_now = now_w.get(vhk, (None, {}))[1]
                            if row_then.get(n.uid, 0) > 0 and row_now and not row_now.get(n.uid):
                                w = row_then[n.uid] / (sum(row_then.values()) or 1)
                                if best is None or w > best[0]:
                                    best = (w, n, vhk)
                if best:
                    out["validator_stopped"] = {**base, "hotkey": best[1].hotkey,
                                                "uid": best[1].uid, "validator": best[2],
                                                "why": "a validator weighted it a day ago "
                                                       "and gives it nothing now"}
        if out["coldkey"] is None:
            counts: dict[str, int] = {}
            for n in snap.neurons:
                counts[n.coldkey] = counts.get(n.coldkey, 0) + 1
            ck, k = max(counts.items(), key=lambda kv: kv[1], default=(None, 0))
            if ck and k >= 2:
                out["coldkey"] = {**base, "coldkey": ck, "hotkeys_here": k,
                                  "why": f"owns {k} hotkeys on this subnet"}
        if out["early_warning"] is None and snap.is_full:
            from .health import check

            line = eviction_order(snap)
            order = [n for n in line if not n.validator_permit]
            rate = store.registrations_per_day(netuid, snap.block)
            warned = [n.hotkey for n in order[:25]
                      if check(snap, n.hotkey, order=line, rate=rate).eviction_risk["level"]
                      == "warn"]
            stages = warning_stages(store, snap, warned)
            hk = next((h for h in warned if stages.get(h) == "preliminary"), None)
            if hk:
                n = snap.by_hotkey(hk)
                out["early_warning"] = {**base, "hotkey": hk, "uid": n.uid,
                                        "why": "first reading of an eviction warning, "
                                               "not confirmed yet"}
        if all(out[k] for k in ("validator_stopped", "evicted", "coldkey", "early_warning")):
            break
    return out


def survival(store: Store, netuid: int, hotkey: str, changes: tuple[float, ...] = (),
             block: int | None = None) -> dict[str, Any]:
    """What-if place in line; on the latest snapshot, or pinned to ``block``."""
    from .simulate import DEFAULT_EMISSION_CHANGES

    snap = store.latest(netuid, at_or_before=block) if block else store.latest(netuid)
    if snap is None:
        return {"error": f"no recorded data for subnet {netuid}"}
    rate = store.registrations_per_day(netuid, snap.block)
    emission_changes = tuple(sorted({0.0, *DEFAULT_EMISSION_CHANGES, *changes}))
    out = {"data": _freshness(store.latest(netuid) or snap, store),
           **asdict(simulate(snap, hotkey, rate, emission_changes=emission_changes))}
    if block:
        out.update({"pinned_block": snap.block, "collected_at": snap.collected_at})
    return out


# The guided tour runs on fixed, recorded mainnet cases, so it tells the same
# story on every visit. Each case is checked against the store when served.
TOUR_CASES: list[dict[str, Any]] = [
    {"key": "evicted", "netuid": 102, "block": 9783418,
     "hotkey": "5F211ox8pCqPHY8dQnPDneB3jUaiP1L2jEHN9LgHm86XXbvE",
     "note": "Recorded while it was number 2 in the eviction line; "
             "it was deregistered about 4 hours later."},
    {"key": "simulator", "netuid": 32, "block": 9792371,
     "hotkey": "5GKdBEZqMnLnuU1G4UkjKFMdv4yPoYaHGMKUgwrYGdiCFZF5",
     "note": "Number 2 in the eviction line at the time; used for a what-if only."},
    {"key": "validator_loss", "netuid": 102, "block": 9792372,
     "hotkey": "5FHbcakGVio9X65xgWUYz5rt1q1g6nkniJK56NusaPECXRA3",
     "note": "Five validators stopped weighting it; checked against the archive node."},
]


def tour(store: Store, extra: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The tour's fixed cases with UID and recording time read from the store."""
    cases = {}
    for c in [*TOUR_CASES, *(extra or [])]:
        snap = store.latest(c["netuid"], at_or_before=c["block"])
        n = next((n for n in snap.neurons if n.hotkey == c["hotkey"]), None) if snap else None
        cases[c["key"]] = {**c, "available": n is not None, "uid": n.uid if n else None,
                           "block": snap.block if snap else c["block"],
                           "collected_at": snap.collected_at if snap else None,
                           "subnet_name": snap.name if snap else None}
    return {"recorded": True, "cases": cases}


def validator_xray(store: Store, netuid: int, hotkey: str, window_hours: float = 24.0,
                   block: int | None = None) -> dict[str, Any]:
    """The X-Ray now, or pinned to ``block`` (the newest snapshot at or before it)."""
    x = xray(store, netuid, hotkey, block,
             window_blocks=int(window_hours * 3600 / BLOCK_SECONDS))
    head = store.latest(netuid, at_or_before=block) if block else store.latest(netuid)
    out = {**asdict(x), "headline": x.headline(),
           "subnet_concentration": subnet_concentration(store, head) if head else None,
           "pinned_block": block}
    if head is not None:
        out["data"] = _freshness(store.latest(netuid), store)
        out["collected_at"] = head.collected_at
    return out


# Explore picks that describe the miner as it is now; the others (evicted,
# coldkey) describe the past or the owner and stay valid.
_LIVE_PICKS = ("critical", "at_risk", "healthy", "early_warning", "validator_stopped")


def drop_gone_examples(store: Store, picks: dict[str, Any]) -> dict[str, Any]:
    """Set a live pick to None when its hotkey is no longer on its subnet, so the
    page falls back to the recorded incident instead of opening a stale case."""
    out = dict(picks)
    here: dict[int, set[str]] = {}
    for key in _LIVE_PICKS:
        p = out.get(key)
        if not p or "hotkey" not in p:
            continue
        if p["netuid"] not in here:
            snap = store.latest(p["netuid"])
            here[p["netuid"]] = {n.hotkey for n in snap.neurons} if snap else set()
        if p["hotkey"] not in here[p["netuid"]]:
            out[key] = None
            out.setdefault("dropped", []).append(key)
    return out


def subnet_concentration(store: Store, snap) -> dict[str, Any] | None:
    """Median concentration over the subnet's miners that validators weight, now.

    Many subnets are scored mostly by a few large validators, so one miner's
    concentration means little without the subnet's usual level beside it.
    """
    from .xray import concentration

    blocks = store.weight_blocks(snap.netuid, None, snap.block)
    if not blocks:
        return None
    stake = {n.hotkey: float(n.total_stake_rao) for n in snap.neurons}
    w = store.load_weights(snap.netuid, blocks[-1])
    support: dict[int, list[float]] = {}
    for vhk, (_u, row) in w.items():
        st = stake.get(vhk, 0.0)
        for uid, x in row.items():
            if x > 0 and st > 0:
                support.setdefault(uid, []).append(x * st)
    miners = {n.uid for n in snap.neurons if not n.validator_permit}
    cs = [concentration(v) for uid, v in support.items() if uid in miners]
    if not cs:
        return None
    return {"miners": len(cs),
            "median_effective": round(statistics.median(c["effective"] for c in cs), 2),
            "median_top1": round(statistics.median(c["top1"] for c in cs), 4),
            "weights_block": blocks[-1]}


def timeline(store: Store, netuid: int, hotkey: str, days: float = 7.0,
             line_cache=None) -> dict[str, Any]:
    head = store.latest(netuid)
    if head is None:
        return {"error": f"no recorded data for subnet {netuid}"}
    start = head.block - int(days * 86400 / BLOCK_SECONDS)
    if line_cache is not None:
        snaps, places = store.timeline_snapshots_cached(netuid, hotkey, start, head.block,
                                                        line_cache)
    else:
        snaps, places = store.timeline_snapshots(netuid, hotkey, start, head.block)
    events = [asdict(e) for e in build_timeline(snaps, hotkey, places)]
    # Stretches with no snapshot: nothing could be seen there, so say so in place.
    times = [(b, t) for b, t in store.snapshot_times(netuid) if b >= start]
    gaps = [b2 - b1 for (b1, _), (b2, _) in zip(times, times[1:], strict=False)]
    if gaps:
        usual = statistics.median(gaps)
        for (b1, t1), (b2, t2) in zip(times, times[1:], strict=False):
            if b2 - b1 > 2 * usual:
                events.append({"kind": "no_data", "block": b1, "at": t1,
                               "detail": {"until_block": b2,
                                          "hours": round((t2 - t1) / 3600, 1),
                                          "note": "no snapshot was collected in this stretch"}})
        events.sort(key=lambda e: e["block"])
    return {"netuid": netuid, "hotkey": hotkey, "data": _freshness(head, store),
            "events": events}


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
            "operational_score": report.operational_score,
            "risk": report.eviction_risk["level"],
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
        # Kept in seconds; hours are for display only and not rounded early, so
        # the minutes shown match the timestamps shown.
        if first_warning:
            secs = [round(f["at"] - first_warning["at"]) for f in (last, gone)]
            summary["warning_lead_seconds"] = secs
            summary["warning_lead_hours"] = [round(x / 3600, 4) for x in secs]
        if first_problem:
            secs = round(gone["at"] - first_problem["at"])
            summary["first_problem"] = first_problem["code"]
            summary["first_problem_lead_seconds"] = secs
            summary["first_problem_lead_hours"] = round(secs / 3600, 4)
    return {"netuid": snaps[0].netuid if snaps else None, "hotkey": hotkey,
            "notes": notes or {}, "frames": frames, "alerts": alerts, "summary": summary}
