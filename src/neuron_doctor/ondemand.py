"""On-demand diagnosis: one live read of a subnet the collector does not record.

Neuron Doctor answers in two modes, and every answer says which:

* **Continuous monitoring**: the collector records the subnets in its config every
  100 blocks and keeps their history. Alerts, the accuracy figures, the forward test
  and root cause analysis come only from this data.
* **On-demand diagnosis**: for any other subnet, one snapshot read from the chain
  when someone asks. It shows what one snapshot supports (the eviction line, the
  place in it, immunity left, incentive and validator weights now) and says what
  it cannot (time until eviction, changes over time, causes, alerts, accuracy).

Limits, as set by the operator on 24 Dec 2026:

* each subnet is read at most once per ``CACHE_SECONDS`` (20 minutes); later
  questions within that time get the same snapshot, with its age;
* at most ``READS_PER_HOUR`` (20) new chain reads per hour in all;
* one read per subnet at a time (a second question waits for the first read);
* the collector goes first: no reads in the minutes around its run, and none for a
  while after it recorded a failed read;
* nothing is written to the history database, so the forward test, the accuracy
  figures and the recorded history never see on-demand data;
* the only statistics kept are anonymous counts per subnet: no hotkeys, no
  addresses.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import Counter, deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .chain import ChainError
from .models import BLOCK_SECONDS, SubnetSnapshot
from .risk import eviction_order, immunity_left, owner_immune_uids, rank_when_immunity_ends

CACHE_SECONDS = 20 * 60
READS_PER_HOUR = 20
COLLECTOR_INTERVAL_S = 100 * BLOCK_SECONDS  # the collector reads every 100 blocks
QUIET_BEFORE_S = 60  # no on-demand read from a minute before the collector is due
STALE_HEARTBEAT_S = COLLECTOR_INTERVAL_S + 600  # ...until its next heartbeat, at most
BACKOFF_AFTER_FAILURE_S = 600  # after the collector recorded a failed read
CHAIN_ERROR_BACKOFF_S = 60
MAX_NETUID = 1024
SS58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{46,48}$")
MODE_ON_DEMAND = "On-demand diagnosis"
MODE_CONTINUOUS = "Continuous monitoring"
NOT_FROM_ONE_SNAPSHOT = [
    "time until eviction (it needs the registration rate over days)",
    "changes over time and their likely causes",
    "alerts and accuracy figures (only recorded subnets are measured)",
]


class Busy(Exception):
    """No new chain read now; ``retry_after`` seconds until one may be possible."""

    def __init__(self, reason: str, retry_after: float):
        super().__init__(reason)
        self.reason = reason
        self.retry_after = max(1, int(retry_after))


class OnDemand:
    def __init__(
        self,
        source_factory: Callable[[], Any],
        *,
        recorded: Callable[[], set[int]] = set,
        heartbeat_path: str | None = None,
        clock: Callable[[], float] = time.time,
        reads_per_hour: int = READS_PER_HOUR,
        cache_seconds: float = CACHE_SECONDS,
    ):
        self._factory = source_factory
        self._source = None
        self._recorded = recorded
        self._heartbeat = Path(heartbeat_path) if heartbeat_path else None
        self._clock = clock
        self.reads_per_hour = reads_per_hour
        self.cache_seconds = cache_seconds
        self._cache: dict[int, tuple[float, SubnetSnapshot]] = {}
        self._locks: dict[int, threading.Lock] = {}
        self._guard = threading.Lock()
        self._client = threading.Lock()
        self._reads: deque[float] = deque()
        self._error_until = 0.0
        # Anonymous counts per subnet: no hotkey, no address.
        self.requests: Counter[int] = Counter()
        self.reads: Counter[int] = Counter()
        self.from_cache: Counter[int] = Counter()
        self.refused: Counter[str] = Counter()

    # --- limits ---------------------------------------------------------------
    def _lock(self, netuid: int) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(netuid, threading.Lock())

    def collector_busy(self, now: float) -> Busy | None:
        """Why the collector should have the chain to itself now, if it should."""
        if self._heartbeat is None:
            return None
        try:
            beat = json.loads(self._heartbeat.read_text(encoding="utf-8"))
            at = float(beat["at"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        age = now - at
        if not beat.get("ok", True) and age < BACKOFF_AFTER_FAILURE_S:
            return Busy("the collector recorded a failed read; it goes first",
                        BACKOFF_AFTER_FAILURE_S - age)
        # The heartbeat is written when a run ends; the next run starts about one
        # interval after the last one started. From a minute before it is due until
        # it writes the next heartbeat, the chain is the collector's. A heartbeat
        # older than STALE_HEARTBEAT_S means the collector is not running at all.
        if COLLECTOR_INTERVAL_S - QUIET_BEFORE_S <= age <= STALE_HEARTBEAT_S:
            return Busy("the collector is about to run or running; it goes first", 30)
        return None

    def _budget(self, now: float) -> Busy | None:
        while self._reads and self._reads[0] <= now - 3600:
            self._reads.popleft()
        if len(self._reads) >= self.reads_per_hour:
            return Busy(f"the limit of {self.reads_per_hour} new chain reads an hour is used up",
                        self._reads[0] + 3600 - now)
        return None

    # --- reading --------------------------------------------------------------
    def snapshot(self, netuid: int) -> tuple[SubnetSnapshot, float, bool]:
        """(snapshot, when it was read, from cache). Raises Busy or ChainError."""
        with self._lock(netuid):  # one read per subnet at a time
            now = self._clock()
            cached = self._cache.get(netuid)
            if cached is not None and now - cached[0] < self.cache_seconds:
                self.from_cache[netuid] += 1
                return cached[1], cached[0], True
            with self._guard:
                why = (self._budget(now) or self.collector_busy(now)
                       or (Busy("the chain did not answer just now", self._error_until - now)
                           if now < self._error_until else None))
                if why is not None:
                    self.refused[why.reason] += 1
                    raise why
                self._reads.append(now)
            with self._client:
                try:
                    if self._source is None:
                        self._source = self._factory()
                    snap = self._source.snapshot(netuid, with_weights=True)
                except ChainError:
                    self._error_until = self._clock() + CHAIN_ERROR_BACKOFF_S
                    raise
            self.reads[netuid] += 1
            self._cache[netuid] = (now, snap)
            return snap, now, False

    def diagnose(self, netuid: int, hotkey: str | None = None, top: int = 10) -> dict[str, Any]:
        if not 0 < netuid < MAX_NETUID:
            return {"error": f"subnet {netuid} is out of range", "status": 400}
        if hotkey is not None and not SS58.match(hotkey):
            return {"error": "that is not an SS58 address", "status": 400}
        self.requests[netuid] += 1
        if netuid in self._recorded():
            out: dict[str, Any] = {
                "mode": MODE_CONTINUOUS, "netuid": netuid,
                "message": "This subnet is recorded every 100 blocks: its subnet page and the "
                           "regular diagnosis have its history, alerts and accuracy figures.",
                "page": f"#/subnet/{netuid}", "api": f"/api/line/{netuid}"}
            if hotkey:
                out["page"] = f"#/check/{netuid}/{hotkey}"
                out["api"] = f"/api/diagnosis/{netuid}/{hotkey}"
            return out
        try:
            snap, read_at, cached = self.snapshot(netuid)
        except ChainError as exc:
            missing = "does not exist" in str(exc)
            return {"error": f"subnet {netuid} does not exist" if missing
                    else "the chain could not be read just now", "status": 404 if missing else 502}
        return describe(snap, hotkey, top=top, cached=cached, read_at=read_at,
                        now=self._clock())

    def stats(self) -> dict[str, Any]:
        now = self._clock()
        with self._guard:
            self._budget(now)
            used = len(self._reads)
        return {
            "mode": MODE_ON_DEMAND, "reads_last_hour": used, "reads_per_hour_limit":
            self.reads_per_hour, "cache_minutes": self.cache_seconds / 60,
            "per_subnet": [{"netuid": n, "requests": self.requests[n], "chain_reads":
                            self.reads[n], "answered_from_cache": self.from_cache[n]}
                           for n in sorted(self.requests)],
            "refused": dict(self.refused),
            "note": "Counts per subnet since the site last started; no hotkeys or addresses.",
        }


def describe(snap: SubnetSnapshot, hotkey: str | None = None, *, top: int = 10,
             cached: bool = False, read_at: float | None = None,
             now: float | None = None) -> dict[str, Any]:
    """What one snapshot supports, and nothing it does not."""
    from .health import check

    now = time.time() if now is None else now
    read_at = snap.collected_at if read_at is None else read_at
    order = eviction_order(snap)
    place = {n.uid: i + 1 for i, n in enumerate(order)}
    protected = owner_immune_uids(snap)
    miners = [n for n in snap.neurons if not n.validator_permit]
    out: dict[str, Any] = {
        "mode": MODE_ON_DEMAND,
        "netuid": snap.netuid, "name": snap.name, "block": snap.block,
        "read_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(read_at)),
        "age_minutes": round(max(0.0, now - read_at) / 60, 1),
        "from_cache": cached,
        "coverage": "one snapshot, no history",
        "subnet": {
            "neurons": len(snap.neurons), "full": snap.is_full,
            "immunity_period_blocks": snap.immunity_period,
            "eviction_candidates": len(order),
            "immune": sum(1 for n in snap.neurons if immunity_left(n, snap) > 0),
            "owner_protected": len(protected),
            "validators": len(snap.neurons) - len(miners),
            "miners_with_zero_incentive": sum(1 for n in miners if not n.incentive),
        },
        "line": [{"place": i + 1, "uid": n.uid, "hotkey": n.hotkey,
                  "emission_alpha": n.emission_rao / 1e9,
                  "registered_days_ago": round((snap.block - n.block_at_registration)
                                               * BLOCK_SECONDS / 86400, 1)}
                 for i, n in enumerate(order[:top])],
        "not_shown": NOT_FROM_ONE_SNAPSHOT,
    }
    if hotkey is None:
        return out
    n = snap.by_hotkey(hotkey)
    if n is None:
        out["hotkey"] = {"hotkey": hotkey, "registered": False,
                         "note": "Not registered on this subnet at this block. One snapshot "
                                 "cannot tell whether it was evicted or never registered."}
        return out
    report = check(snap, hotkey, order=order)
    left = immunity_left(n, snap)
    h: dict[str, Any] = {
        "hotkey": hotkey, "registered": True, "uid": n.uid, "role": report.role,
        "incentive": n.incentive, "emission_alpha": n.emission_rao / 1e9,
        "validators_weighting": n.w_in_count,
        "immunity_blocks_left": left,
        "immunity_hours_left": round(left * BLOCK_SECONDS / 3600, 1),
        "owner_protected": n.uid in protected,
        "place_in_line": place.get(n.uid), "eviction_candidates": len(order),
        "findings": [{"code": f.code, "severity": f.severity, "title": f.title}
                     for f in report.findings],
    }
    if left > 0 and snap.is_full:
        rank, cands = rank_when_immunity_ends(snap, n.uid)
        h["place_when_immunity_ends"] = rank
        h["candidates_when_immunity_ends"] = cands
    out["hotkey"] = h
    return out
