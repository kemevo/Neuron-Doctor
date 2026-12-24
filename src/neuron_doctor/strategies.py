"""Shadow comparison of eviction-warning strategies on recorded snapshots.

The live engine and the prospective test are not touched: the snapshots are
stepped through once, as in the replay, and every miner registration's
eviction-risk reading is kept (severity, place in line, time left). Each
strategy is then a small state machine over those readings, so all of them
see exactly the same data. Nothing is sent anywhere.

Strategies (critical risk opens on the first reading in every one of them):

- A: the live rule. A warning opens after two risky readings in a row.
- B: a warning opens on the first risky reading.
- C: tiered. A preliminary warning on the first risky reading (B), a
  confirmed warning on the second (A). By default only confirmed and critical
  warnings go to Telegram; preliminary ones show on the web.
- D: adaptive by risk. Opens on the first reading when the time left is 1.5
  hours or less, otherwise after two readings.
- E: adaptive by change. Opens on the first reading when the place in line
  moved 5 or more places closer, or the time left halved, since the previous
  snapshot; otherwise after two readings.

D and E were fixed before the results were seen. Scoring follows the replay:
per registration, a 48-hour horizon, the same exclusions.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable
from dataclasses import dataclass, field

from .health import CRITICAL, WARN
from .models import BLOCK_SECONDS, SubnetSnapshot
from .replay import Stepper

CODE = "EVICTION_RISK"
CLEAR = 2
STRATEGIES = ("A", "B", "C", "D", "E")
LEAD_MINUTES = (30, 60, 120)


@dataclass
class Reading:
    block: int
    sev: str | None  # critical / warn / None (no eviction-risk finding)
    rank: int | None
    eta: float | None


@dataclass
class Recording:
    netuid: int
    first_block: int = 0
    last_block: int = 0
    snapshots: int = 0
    interval: float = 100.0
    readings: dict[tuple[str, int], list[Reading]] = field(default_factory=dict)
    # (life, last_seen, gone_by, excluded reason or None)
    evictions: list[tuple[tuple[str, int], int, int, str | None]] = field(default_factory=list)
    new_registrations: dict[int, int] = field(default_factory=dict)  # snapshot block -> count
    blocks: list[int] = field(default_factory=list)
    hotkey_blocks: int = 0


def record(snapshots: Iterable[SubnetSnapshot]) -> Recording:
    """One pass over a subnet's snapshots: every miner's eviction-risk readings."""
    stepper = Stepper()
    rec: Recording | None = None
    seen: dict[tuple[str, int], int] = {}
    prev_lives: set | None = None
    prev_block = None
    for snap in snapshots:
        if rec is None:
            rec = Recording(snap.netuid, first_block=snap.block)
        rec.snapshots += 1
        rec.last_block = snap.block
        rec.blocks.append(snap.block)
        evicted, checked, _ = stepper.step(snap)
        for e in evicted:
            immune = e.immunity_left > e.gone_by - e.last_seen
            why = ("seen_in_fewer_than_two_snapshots" if seen.get(e.life, 0) < 2
                   else "still_immune_after_the_next_snapshot" if immune else None)
            rec.evictions.append((e.life, e.last_seen, e.gone_by, why))
        lives = {(n.hotkey, n.block_at_registration) for n in snap.neurons}
        if prev_lives is not None:
            rec.new_registrations[snap.block] = len(lives - prev_lives)
        prev_lives = lives
        for life in lives:
            seen[life] = seen.get(life, 0) + 1
        for c in checked:
            if c.life[1] == -1:
                continue
            f = next((f for f in c.report.findings if f.code == CODE), None)
            m = c.report.metrics or {}
            sev = f.severity if f is not None and f.severity in (CRITICAL, WARN) else None
            rec.readings.setdefault(c.life, []).append(
                Reading(snap.block, sev, m.get("eviction_rank"), m.get("eviction_eta_hours")))
            if prev_block is not None:
                rec.hotkey_blocks += snap.block - prev_block
        prev_block = snap.block
    if rec is None:
        raise ValueError("no snapshots")
    gaps = [b - a for a, b in zip(rec.blocks, rec.blocks[1:], strict=False)]
    rec.interval = statistics.median(gaps) if gaps else 100.0
    return rec


def _needed(strategy: str, r: Reading, prev: Reading | None) -> int:
    if r.sev == CRITICAL:
        return 1
    if strategy == "B":
        return 1
    if strategy == "D":
        return 1 if r.eta is not None and r.eta <= 1.5 else 2
    if strategy == "E":
        if prev is not None and prev.rank is not None and r.rank is not None \
                and prev.rank - r.rank >= 5:
            return 1
        if prev is not None and prev.eta is not None and r.eta is not None \
                and r.eta <= 0.5 * prev.eta:
            return 1
        return 2
    return 2  # A (and C's confirmed tier)


def events(strategy: str, readings: list[Reading]) -> list[tuple[str, int]]:
    """(kind, block) events of one registration under a strategy: open/escalate/close."""
    out: list[tuple[str, int]] = []
    open_sev = None
    pending = absent = 0
    prev = None
    for r in readings:
        if r.sev is not None:
            absent = 0
            if open_sev is not None:
                if r.sev == CRITICAL and open_sev != CRITICAL:
                    out.append(("escalate", r.block))
                open_sev = r.sev
            else:
                pending += 1
                if pending >= _needed(strategy, r, prev):
                    pending = 0
                    open_sev = r.sev
                    out.append(("open", r.block))
        else:
            pending = 0
            if open_sev is not None:
                absent += 1
                if absent >= CLEAR:
                    open_sev = None
                    absent = 0
                    out.append(("close", r.block))
        prev = r
    return out


def _pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 2)


def score(rec: Recording, evs: dict[tuple[str, int], list[tuple[str, int]]],
          telegram: dict | None = None, horizon_hours: float = 48.0) -> dict:
    """Replay-style score of one strategy's events. ``telegram``: the events sent there."""
    horizon = int(horizon_hours * 3600 / BLOCK_SECONDS)
    gone_at: dict = {}
    for life, _ls, g, _w in rec.evictions:
        gone_at.setdefault(life, []).append(g)
    evaluated = warned = 0
    leads: list[float] = []
    lead_upper: list[float] = []
    for life, last_seen, gone_by, why in rec.evictions:
        if why is not None:
            continue
        evaluated += 1
        before = [b for k, b in evs.get(life, []) if k in ("open", "escalate")
                  and gone_by - horizon <= b <= last_seen]
        if before:
            warned += 1
            leads.append((last_seen - min(before)) * BLOCK_SECONDS / 60)
            lead_upper.append((gone_by - min(before)) * BLOCK_SECONDS / 60)
    judged_alerts = bad_alerts = judged_inc = bad_inc = self_resolved = 0
    for life, es in evs.items():
        closes = [b for k, b in es if k == "close"]
        for k, b in es:
            if k not in ("open", "escalate") or b + horizon > rec.last_block:
                continue
            hit = any(b <= g <= b + horizon for g in gone_at.get(life, []))
            judged_alerts += 1
            bad_alerts += not hit
            if k == "open":
                judged_inc += 1
                bad_inc += not hit
                if not hit and any(c > b for c in closes):
                    self_resolved += 1
    weeks = rec.hotkey_blocks * BLOCK_SECONDS / (7 * 86400)
    sent = telegram if telegram is not None else evs
    n_sent = sum(len(v) for v in sent.values())
    return {
        "evaluated": evaluated, "warned": warned,
        "recall": round(warned / evaluated, 4) if evaluated else None,
        "alert_precision": round(1 - bad_alerts / judged_alerts, 4) if judged_alerts else None,
        "incident_precision": round(1 - bad_inc / judged_inc, 4) if judged_inc else None,
        "judged_alerts": judged_alerts, "judged_incidents": judged_inc,
        "unnecessary_alerts": bad_alerts, "unnecessary_incidents": bad_inc,
        "self_resolved": self_resolved, "hotkey_weeks": round(weeks, 3),
        "leads": [round(x, 1) for x in leads],
        # Lead to the last snapshot that still had it (a lower bound), in minutes.
        "lead_minutes": {"p10": _pct(leads, .1), "p25": _pct(leads, .25),
                         "median": _pct(leads, .5), "p75": _pct(leads, .75),
                         "p90": _pct(leads, .9)},
        "median_lead_minutes_upper": _pct(lead_upper, .5),
        # Share of all evaluated evictions warned at least this long before.
        "warned_at_least": {f"{m}min": round(sum(1 for x in leads if x >= m) / evaluated, 4)
                            if evaluated else None for m in LEAD_MINUTES},
        "unnecessary_per_hotkey_week": round(bad_alerts / weeks, 3) if weeks else None,
        "self_resolved_share": round(self_resolved / judged_inc, 4) if judged_inc else None,
        "telegram_messages": n_sent,
        "telegram_per_hotkey_week": round(n_sent / weeks, 3) if weeks else None,
    }


def compare(rec: Recording) -> dict:
    """Every strategy on one recording, plus why A's late or missed warnings were late."""
    per = {s: {life: events(s if s != "C" else "B", rs) for life, rs in rec.readings.items()}
           for s in ("A", "B", "D", "E", "C")}
    out = {s: score(rec, per[s]) for s in ("A", "B", "D", "E")}
    # C: preliminary tier = B's opens, confirmed tier = A's events. Leads and precision
    # are those of the preliminary tier; Telegram gets A's events by default, or A's
    # plus the preliminary opens when a user opts in.
    opt_in = {life: per["A"][life] + [e for e in per["C"][life] if e[0] == "open"
                                       and ("open", e[1]) not in per["A"][life]]
              for life in rec.readings}
    c = score(rec, per["C"], telegram=per["A"])
    c["telegram_messages_with_preliminary"] = score(rec, per["C"], telegram=opt_in)[
        "telegram_messages"]
    c["telegram_per_hotkey_week_with_preliminary"] = score(rec, per["C"], telegram=opt_in)[
        "telegram_per_hotkey_week"]
    c["confirmed_tier"] = {k: out["A"][k] for k in ("recall", "alert_precision",
                                                     "incident_precision")}
    out["C"] = c
    return {"netuid": rec.netuid, "snapshots": rec.snapshots,
            "blocks": [rec.first_block, rec.last_block],
            "snapshot_interval_blocks": rec.interval,
            "strategies": out, "late_causes": late_causes(rec, per["A"]),
            "adaptive_followups": followups(rec)}


def late_causes(rec: Recording, a_events: dict, late_minutes: int = 60) -> dict:
    """Why evictions were warned under ``late_minutes`` before (or not at all) under A.

    Each late case gets every cause that applies, and one primary cause:
    - two_reading_rule: the first risky reading came before A's warning, so
      opening on it would have warned earlier;
    - immunity_ended: still immune at the reading before the first risky one;
    - registration_burst: the jump into the warning zone came with at least
      max(3, half the places moved) new registrations in that interval;
    - emission_rank_change: the place in line jumped 5 or more places with
      fewer registrations than that, so its emission fell behind the others;
    - other: none of these (for example a steady slide that A caught late).
    """
    horizon = int(48 * 3600 / BLOCK_SECONDS)
    counts = {k: 0 for k in ("two_reading_rule", "immunity_ended", "registration_burst",
                             "emission_rank_change", "other")}
    primary = dict(counts)
    late = missed = total = 0
    examples = []
    for life, last_seen, gone_by, why in rec.evictions:
        if why is not None:
            continue
        total += 1
        rs = rec.readings.get(life, [])
        alerts = [b for k, b in a_events.get(life, []) if k in ("open", "escalate")
                  and gone_by - horizon <= b <= last_seen]
        lead = (last_seen - min(alerts)) * BLOCK_SECONDS / 60 if alerts else None
        if lead is not None and lead >= late_minutes:
            continue
        if lead is None:
            missed += 1
        else:
            late += 1
        window = [r for r in rs if gone_by - horizon <= r.block <= last_seen]
        first = next((i for i, r in enumerate(window) if r.sev is not None), None)
        causes = []
        if first is not None and alerts and window[first].block < min(alerts):
            causes.append("two_reading_rule")
        if first is not None and first > 0:
            before, at = window[first - 1], window[first]
            if before.rank is None:
                causes.append("immunity_ended")
            elif at.rank is not None and before.rank - at.rank >= 5:
                regs = rec.new_registrations.get(at.block, 0)
                causes.append("registration_burst"
                              if regs >= max(3, (before.rank - at.rank) / 2)
                              else "emission_rank_change")
        elif first == 0:
            idx = rs.index(window[0])
            if idx > 0 and rs[idx - 1].rank is None:
                causes.append("immunity_ended")
        if not causes:
            causes.append("other")
        for c in causes:
            counts[c] += 1
        main = next(c for c in ("immunity_ended", "registration_burst", "emission_rank_change",
                                "two_reading_rule", "other") if c in causes)
        primary[main] += 1
        if len(examples) < 5:
            examples.append({"hotkey": life[0], "registered_at_block": life[1],
                             "gone_by_block": gone_by, "lead_minutes": lead, "causes": causes})
    return {"evaluated": total, "late_under_minutes": late_minutes, "late": late,
            "missed": missed, "causes_any": counts, "primary_cause": primary,
            "examples": examples}


def followups(rec: Recording) -> dict:
    """How often an adaptive collector would take an extra snapshot.

    Counts snapshots where at least one miner had a first risky reading (a
    warning pending confirmation). This sizes the extra reads only; the benefit
    of a 10- or 25-block follow-up cannot be measured from 100-block data.
    """
    triggers = 0
    by_block: dict[int, int] = {}
    for rs in rec.readings.values():
        prev = None
        for r in rs:
            if r.sev == WARN and (prev is None or prev.sev is None):
                by_block[r.block] = by_block.get(r.block, 0) + 1
            prev = r
    triggers = len(by_block)
    return {"snapshots": rec.snapshots, "snapshots_with_a_new_pending_warning": triggers,
            "share": round(triggers / rec.snapshots, 4) if rec.snapshots else None,
            "extra_reads_per_day": round(triggers / (rec.snapshots * rec.interval / 7200), 1)
            if rec.snapshots else None}


def totals(results: list[dict]) -> dict:
    """All subnets together, per strategy (sums, then ratios)."""
    out = {}
    for s in STRATEGIES:
        rows = [r["strategies"][s] for r in results]

        def tot(k, rows=rows):
            return sum(x[k] for x in rows)

        ev, wa = tot("evaluated"), tot("warned")
        ja, ji, wk = tot("judged_alerts"), tot("judged_incidents"), tot("hotkey_weeks")
        leads = [x for r in rows for x in r["leads"]]
        out[s] = {
            "evaluated": ev, "warned": wa, "recall": round(wa / ev, 4) if ev else None,
            "alert_precision": round(1 - tot("unnecessary_alerts") / ja, 4) if ja else None,
            "incident_precision": round(1 - tot("unnecessary_incidents") / ji, 4) if ji else None,
            "lead_minutes": {"p10": _pct(leads, .1), "p25": _pct(leads, .25),
                             "median": _pct(leads, .5), "p75": _pct(leads, .75),
                             "p90": _pct(leads, .9)},
            "warned_at_least": {f"{m}min": round(sum(1 for x in leads if x >= m) / ev, 4)
                                if ev else None for m in LEAD_MINUTES},
            "unnecessary_per_hotkey_week": round(tot("unnecessary_alerts") / wk, 3) if wk else None,
            "self_resolved_share": round(tot("self_resolved") / ji, 4) if ji else None,
            "telegram_messages": tot("telegram_messages"),
            "telegram_per_hotkey_week": round(tot("telegram_messages") / wk, 3) if wk else None,
        }
    return out
