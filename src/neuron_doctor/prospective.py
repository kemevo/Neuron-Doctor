"""Prospective validation: log eviction warnings when they are made, score them later.

The accuracy report replays recorded data with today's rules, rules that were
tuned on that same data. This measures the other way round. A frozen copy of
the engine (one git commit, one set of thresholds, written to ``manifest.json``)
follows every miner on each new snapshot as the collector records it, and
appends every eviction warning to ``log.jsonl`` the moment it is made, with
the wall-clock time it was written. Each line carries the hash of the line
before it, so a line changed or removed later breaks the chain.

``score`` reads the log alone and matches warnings with the evictions logged
after them, per registration, with the same rules as the replay. A warning
whose 48 hours have not passed yet is reported as pending, not as right or
wrong. Gaps in the collector's snapshots are reported too.

Nothing here sends a notification: the log is the only output.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import statistics
import time
from pathlib import Path
from typing import Any

from . import alerts as _alerts
from . import health as _health
from .models import BLOCK_SECONDS
from .replay import HISTORY_WINDOW, WARNING_CODE, Stepper
from .store import Store

HORIZON_HOURS = 48.0
GENESIS = "0" * 64


def thresholds() -> dict[str, Any]:
    """The settings that decide when an eviction warning opens, for the manifest."""
    keys = ["EVICTION_WARN_RANK", "EVICTION_WARN_FRACTION", "EVICTION_WARN_HOURS",
            "EVICTION_CRITICAL_HOURS", "IMMUNITY_WARN_BLOCKS"]
    out: dict[str, Any] = {k: getattr(_health, k) for k in keys}
    eng = _alerts.AlertEngine()
    out.update({"confirm_readings": eng.confirm, "clear_readings": eng.clear,
                "critical_eviction_opens_at_once": eng.urgent_eviction})
    return out


def _now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def record_key(rec: dict[str, Any]) -> tuple:
    """What makes a record unique, so one that was already written is never written twice."""
    t = rec.get("type")
    if t == "warning":
        return (t, rec.get("kind"), rec.get("netuid"), rec.get("block"), rec.get("hotkey"))
    if t == "eviction":
        return (t, rec.get("netuid"), rec.get("gone_by_block"), rec.get("hotkey"),
                rec.get("registered_at_block"))
    if t == "snapshot":
        return (t, rec.get("netuid"), rec.get("block"))
    return (t, rec.get("netuid"), rec.get("block"), rec.get("seq"))


def _parse(path: Path) -> tuple[list[dict[str, Any]], bool, int]:
    """Records, whether the hash chain is intact, and how many lines could not be read.

    A line that is not valid JSON is what a crash in the middle of a write leaves
    behind; it holds no record and is skipped, and the chain is checked across it.
    """
    recs, prev, ok, damaged = [], GENESIS, True, 0
    if not path.exists():
        return recs, ok, damaged
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            damaged += 1
            continue
        body = {k: v for k, v in rec.items() if k != "hash"}
        digest = hashlib.sha256(
            json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if rec.get("prev") != prev or digest != rec.get("hash"):
            ok = False
        prev = rec.get("hash")
        recs.append(rec)
    return recs, ok, damaged


class Log:
    """Append-only JSON lines, each with the hash of the line before it.

    The records of one snapshot are written together in one call, and a record
    already in the file (same key) is never written again, so a restart after a
    crash in the middle of a snapshot leaves no duplicate.
    """

    def __init__(self, path: Path):
        self.path = path
        self.last_hash = GENESIS
        self.seq = 0
        self.keys: set[tuple] = set()
        recs, _, _ = _parse(path)
        for rec in recs:
            self.last_hash, self.seq = rec["hash"], rec["seq"]
            self.keys.add(record_key(rec))
        if path.exists() and path.stat().st_size and not path.read_bytes().endswith(b"\n"):
            with path.open("a") as f:  # keep a torn last line apart from what follows
                f.write("\n")

    def write_many(self, recs: list[dict[str, Any]]) -> int:
        lines = []
        for rec in recs:
            key = record_key(rec)
            if key in self.keys:
                continue
            self.seq += 1
            full = {"seq": self.seq, "logged_at": _now(), **rec, "prev": self.last_hash}
            body = json.dumps(full, sort_keys=True, separators=(",", ":"))
            full["hash"] = hashlib.sha256(body.encode()).hexdigest()
            lines.append(json.dumps(full, sort_keys=True, separators=(",", ":")) + "\n")
            self.last_hash = full["hash"]
            self.keys.add(key)
        if lines:
            with self.path.open("a") as f:
                f.write("".join(lines))
                f.flush()
                os.fsync(f.fileno())
        return len(lines)

    def write(self, rec: dict[str, Any]) -> None:
        self.write_many([rec])


def read_log(path: Path) -> tuple[list[dict[str, Any]], bool]:
    """The records and whether the hash chain is intact."""
    recs, ok, _ = _parse(path)
    return recs, ok


class Recorder:
    """Follows the collector's database and logs what the frozen engine says."""

    def __init__(self, db: str, out: str, netuids: list[int], commit: str):
        self.db, self.out, self.netuids, self.commit = db, Path(out), netuids, commit
        self.out.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.out / "manifest.json"
        self.log = Log(self.out / "log.jsonl")
        self.steppers: dict[int, Stepper] = {}
        self.done: dict[int, int] = {}  # last block processed per subnet
        self.seen: dict[int, dict[tuple[str, int], int]] = {}

    def start(self) -> dict[str, Any]:
        with Store(self.db, read_only=True) as store:
            heads = {n: store.latest_block(n) for n in self.netuids}
        if self.manifest_path.exists():
            manifest = json.loads(self.manifest_path.read_text())
            if manifest["engine_commit"] != self.commit:
                raise SystemExit(
                    f"this log was started with engine {manifest['engine_commit']}, not "
                    f"{self.commit}: the rules are frozen, start a new log instead")
        else:
            manifest = {
                "engine_commit": self.commit,
                "started_at": _now(),
                "horizon_hours": HORIZON_HOURS,
                "thresholds": thresholds(),
                # Only snapshots after these blocks are judged: nothing the rules saw
                # while they were being written.
                "start_blocks": {str(n): heads[n] for n in self.netuids if heads[n]},
                "watching": "every miner on the listed subnets; no notifications are sent",
            }
            self.manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
        self.manifest = manifest
        # After a restart, step through what was already logged without writing,
        # so the engine has the same state it had.
        logged: dict[int, int] = {}
        if self.log.seq:
            for rec in read_log(self.log.path)[0]:
                if rec["type"] == "snapshot":
                    logged[rec["netuid"]] = max(logged.get(rec["netuid"], 0), rec["block"])
        for n in self.netuids:
            start = int(manifest["start_blocks"].get(str(n), 0))
            self.steppers[n] = Stepper()
            self.seen[n] = {}
            # Warm up on the three days before the start, as the live engine has that
            # history too; nothing from before the start is logged or judged.
            self.done[n] = start - HISTORY_WINDOW - 1
            self._advance(n, until=start, write=False)
            self.done[n] = start
            # Every subnet's standing warnings, each subnet on its own. After a
            # restart the warm-up gives the same ones again and the log skips them.
            self._standing(n, start)
            if logged.get(n, 0) > start:
                self._advance(n, until=logged[n], write=False)
        return manifest

    def _standing(self, netuid: int, start: int) -> None:
        """Eviction warnings already open when the log starts, logged once as such.

        The warm-up opened them from data before the start, so they were known
        at the start and count from then; leaving them out would score the
        first evictions as missed.
        """
        engine = self.steppers[netuid].engine
        with Store(self.db, read_only=True) as store:
            snap = store.load(netuid, start)
        if snap is None:
            return
        recs = []
        for nr in snap.neurons:
            f = engine.open_alerts(netuid, nr.hotkey).get(WARNING_CODE)
            if f is None:
                continue
            recs.append({
                "type": "warning", "kind": "open_at_start", "severity": f.severity,
                "netuid": netuid, "block": start, "snapshot_at": snap.collected_at,
                "hotkey": nr.hotkey, "registered_at_block": nr.block_at_registration,
                "uid": nr.uid, "rank": f.evidence.get("rank"),
                "candidates": f.evidence.get("candidates"),
                "eta_hours": f.evidence.get("eta_hours"),
            })
        self.log.write_many(recs)

    def _advance(self, netuid: int, until: int | None = None, write: bool = True) -> int:
        count = 0
        with Store(self.db, read_only=True) as store:
            end = until if until is not None else store.latest_block(netuid)
            if end is None or end <= self.done[netuid]:
                return 0
            for snap in store.iter_snapshots(netuid, self.done[netuid] + 1, end):
                self._one(snap, write)
                count += 1
        return count

    def _one(self, snap, write: bool) -> None:
        n = snap.netuid
        evicted, checked, _ = self.steppers[n].step(snap)
        seen = self.seen[n]
        recs: list[dict[str, Any]] = []
        for e in evicted:
            recs.append({
                "type": "eviction", "netuid": n, "hotkey": e.life[0],
                "registered_at_block": e.life[1], "uid": e.uid,
                "last_seen_block": e.last_seen, "gone_by_block": e.gone_by,
                "immunity_blocks_left": e.immunity_left,
                "snapshots_seen": seen.get(e.life, 0),
            })
        for nr in snap.neurons:
            life = (nr.hotkey, nr.block_at_registration)
            seen[life] = seen.get(life, 0) + 1
        for c in checked:
            for a in c.alerts:
                if a.code != WARNING_CODE:
                    continue
                m = c.report.metrics or {}
                recs.append({
                    "type": "warning", "kind": a.kind, "severity": a.severity,
                    "netuid": n, "block": snap.block, "snapshot_at": snap.collected_at,
                    "hotkey": c.hotkey, "registered_at_block": c.life[1],
                    "uid": c.report.uid, "rank": m.get("eviction_rank"),
                    "candidates": m.get("eviction_candidates"),
                    "eta_hours": m.get("eviction_eta_hours"),
                })
        recs.append({"type": "snapshot", "netuid": n, "block": snap.block,
                     "snapshot_at": snap.collected_at, "neurons": len(snap.neurons)})
        if write:
            # One write for the whole snapshot, completion record last; anything of it
            # already written before a crash is skipped by its key.
            self.log.write_many(recs)
        self.done[n] = snap.block

    def poll(self) -> int:
        return sum(self._advance(n) for n in self.netuids)

    def run(self, every: float = 60.0) -> None:  # pragma: no cover - long-running loop
        self.start()
        while True:
            try:
                self.poll()
            except Exception as exc:  # keep going; the gap shows in the score
                print(f"prospective: {exc!r}", flush=True)
            time.sleep(every)


def _epoch(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, int | float):
        return float(v)
    return _logged(v)


def _logged(v: Any) -> float | None:
    if not v:
        return None
    try:
        return dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _spread(xs: list[float]) -> dict[str, Any] | None:
    if not xs:
        return None
    xs = sorted(xs)
    return {"count": len(xs), "median": round(statistics.median(xs), 1),
            "p95": round(xs[min(len(xs) - 1, int(0.95 * len(xs)))], 1),
            "max": round(xs[-1], 1)}


def eviction_blocks_from(store) -> Any:
    """A resolver for ``score``: the exact block an eviction happened at, read from
    the registration block of the neuron that took the uid (None if it cannot tell)."""

    def resolve(netuid: int, uid: int, last_seen: int, gone_by: int) -> int | None:
        snap = store.load(netuid, gone_by)
        n = snap.by_uid(uid) if snap is not None else None
        if n is None or not last_seen < n.block_at_registration <= gone_by:
            return None
        return int(n.block_at_registration)

    return resolve


def _time_at(block: int, a: tuple[int, float | None], b: tuple[int, float | None]
             ) -> float | None:
    (ba, ta), (bb, tb) = a, b
    if ta is None or tb is None or bb <= ba:
        return tb
    return ta + (tb - ta) * (block - ba) / (bb - ba)


def score(out: str, eviction_blocks: Any = None) -> dict[str, Any]:
    """Match logged warnings with logged evictions, per registration.

    A warning counts only if it was written before the eviction happened, so a
    snapshot processed late (after a restart, say) cannot turn an eviction that had
    already happened into a warned one. ``eviction_blocks(netuid, uid, last_seen,
    gone_by)`` gives the exact eviction block; without it the eviction is taken to
    have happened at the next snapshot, and such evictions are counted apart.
    """
    out_dir = Path(out)
    manifest = json.loads((out_dir / "manifest.json").read_text())
    recs, intact = read_log(out_dir / "log.jsonl")
    horizon = int(manifest["horizon_hours"] * 3600 / BLOCK_SECONDS)
    subnets: dict[int, dict[str, Any]] = {}
    totals = {"evaluated": 0, "warned": 0, "judged": 0, "right": 0, "pending": 0}
    leads: list[float] = []
    clock_leads: list[float] = []  # from when the warning was written, not its block
    delays: list[float] = []  # minutes from snapshot to the warning being written
    after_the_fact = 0  # warnings in the block window but written after the eviction
    time_unknown = 0  # evictions whose exact block could not be read
    for netuid in sorted({int(k) for k in manifest["start_blocks"]}):
        mine = [r for r in recs if r.get("netuid") == netuid]
        snaps = [r for r in mine if r["type"] == "snapshot"]
        last = max((r["block"] for r in snaps), default=None)
        warns: dict[tuple[str, int], list[int]] = {}
        written: dict[tuple[str, int, int], float] = {}
        taken = {r["block"]: _epoch(r.get("snapshot_at")) for r in snaps}
        incidents: list[tuple[tuple[str, int], int]] = []
        for r in mine:
            if r["type"] == "warning" and r["kind"] in ("open", "escalate", "open_at_start"):
                life = (r["hotkey"], r["registered_at_block"])
                warns.setdefault(life, []).append(r["block"])
                at = _logged(r.get("logged_at"))
                written[(*life, r["block"])] = at
                snap_at = _epoch(r.get("snapshot_at"))
                if r["kind"] != "open_at_start" and at is not None and snap_at is not None:
                    delays.append((at - snap_at) / 60)
                if r["kind"] in ("open", "open_at_start"):
                    incidents.append((life, r["block"]))
        gone: dict[tuple[str, int], list[int]] = {}
        evaluated = warned = 0
        excluded: dict[str, int] = {}
        for r in (r for r in mine if r["type"] == "eviction"):
            life = (r["hotkey"], r["registered_at_block"])
            gone.setdefault(life, []).append(r["gone_by_block"])
            interval = r["gone_by_block"] - r["last_seen_block"]
            why = ("seen_in_fewer_than_two_snapshots" if r["snapshots_seen"] < 2
                   else "still_immune_after_the_next_snapshot"
                   if r["immunity_blocks_left"] > interval else None)
            if why:
                excluded[why] = excluded.get(why, 0) + 1
                continue
            evaluated += 1
            exact = (eviction_blocks(netuid, r["uid"], r["last_seen_block"], r["gone_by_block"])
                     if eviction_blocks else None)
            if exact is None:
                time_unknown += 1
            evicted_at = _time_at(exact if exact is not None else r["gone_by_block"],
                                  (r["last_seen_block"], taken.get(r["last_seen_block"])),
                                  (r["gone_by_block"], taken.get(r["gone_by_block"])))
            in_window = [b for b in warns.get(life, [])
                         if r["gone_by_block"] - horizon <= b <= r["last_seen_block"]]
            before = [b for b in in_window
                      if evicted_at is None or written.get((*life, b)) is None
                      or written[(*life, b)] < evicted_at]
            if in_window and not before:
                after_the_fact += 1
            if before:
                warned += 1
                leads.append((r["last_seen_block"] - min(before)) * BLOCK_SECONDS / 3600)
                at = written.get((*life, min(before)))
                seen_at = taken.get(r["last_seen_block"])
                if at is not None and seen_at is not None:
                    clock_leads.append((seen_at - at) / 3600)
        judged = right = pending = 0
        for life, b in incidents:
            if last is None or b + horizon > last:
                pending += 1
                continue
            judged += 1
            if any(b <= g <= b + horizon for g in gone.get(life, [])):
                right += 1
        blocks = [r["block"] for r in snaps]
        steps = [b - a for a, b in zip(blocks, blocks[1:], strict=False)]
        typical = statistics.median(steps) if steps else None
        gaps = [{"from_block": a, "to_block": b,
                 "hours": round((b - a) * BLOCK_SECONDS / 3600, 2)}
                for a, b in zip(blocks, blocks[1:], strict=False)
                if typical and b - a > 2 * typical]
        subnets[netuid] = {
            "netuid": netuid, "start_block": int(manifest["start_blocks"][str(netuid)]),
            "last_block": last, "snapshots": len(snaps),
            "evictions_evaluated": evaluated, "warned": warned,
            "recall": warned / evaluated if evaluated else None,
            "evictions_excluded": excluded,
            "incidents_judged": judged, "incidents_right": right, "incidents_pending": pending,
            "incident_precision": right / judged if judged else None,
            "gaps": gaps,
        }
        for k, v in (("evaluated", evaluated), ("warned", warned), ("judged", judged),
                     ("right", right), ("pending", pending)):
            totals[k] += v
    return {
        "engine_commit": manifest["engine_commit"],
        "started_at": manifest["started_at"],
        "log_intact": intact,
        "log_records": len(recs),
        "last_logged_at": recs[-1]["logged_at"] if recs else None,
        "thresholds": manifest["thresholds"],
        "totals": {
            **totals,
            "recall": totals["warned"] / totals["evaluated"] if totals["evaluated"] else None,
            "incident_precision": totals["right"] / totals["judged"] if totals["judged"] else None,
            "median_lead_hours": round(statistics.median(leads), 2) if leads else None,
            # The same lead measured from the time each warning was written down, so a
            # snapshot processed late cannot make the warning look earlier than it was.
            "median_lead_hours_from_written": (round(statistics.median(clock_leads), 2)
                                               if clock_leads else None),
        },
        "writing_delay_minutes": _spread(delays),
        # Evictions not counted as warned because every warning for them was written
        # after the eviction had already happened.
        "warnings_written_after_the_eviction": after_the_fact,
        "eviction_time_from_next_snapshot": time_unknown,
        "subnets": list(subnets.values()),
    }
