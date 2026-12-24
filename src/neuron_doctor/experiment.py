"""A time-boxed experimental collection that steps aside for the main collector.

It records some subnets more often than the main collector, into its own
database, sends no alerts, and stops by itself:

- when its time is up (the start is kept in a state file, so a restart does
  not extend it);
- when the main collector records a failed read after the experiment started,
  because both use the same public RPC and the main one comes first;
- when its own reads hit a rate limit, or fail three times in a row.

The reason is written to the state file; the process then exits 0, which the
compose service (restart: on-failure) does not restart.
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

RATE_WORDS = ("429", "rate limit", "too many requests", "ratelimit")


@dataclass
class Guard:
    state_path: Path
    main_db: str
    days: float
    clock: object = time.time

    def __post_init__(self):
        self.state_path = Path(self.state_path)
        self.state = (json.loads(self.state_path.read_text())
                      if self.state_path.exists() else {})
        if "started_at" not in self.state:
            self.state["started_at"] = self.clock()
            self._save()

    @property
    def finished(self) -> str | None:
        return self.state.get("stopped_reason")

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, indent=1) + "\n")

    def stop(self, reason: str) -> str:
        self.state.update({"stopped_reason": reason, "stopped_at": self.clock()})
        self._save()
        return reason

    def main_failures(self) -> int:
        """Failed reads the main collector recorded since the experiment started."""
        try:
            con = sqlite3.connect(f"file:{self.main_db}?mode=ro", uri=True, timeout=10)
            try:
                return con.execute(
                    "SELECT COUNT(*) FROM collector_runs WHERE ok = 0 AND started_at >= ?",
                    (self.state["started_at"],)).fetchone()[0]
            finally:
                con.close()
        except sqlite3.Error:
            return 0  # cannot read it now; the next cycle tries again

    def check(self, results: dict[int, str], own_failures: dict[int, int]) -> str | None:
        """None to go on, or why to stop (also written to the state file)."""
        if self.finished:
            return self.finished
        if self.clock() - self.state["started_at"] >= self.days * 86400:
            return self.stop(f"finished: {self.days:g} days")
        bad = self.main_failures()
        if bad:
            return self.stop(f"main collector recorded {bad} failed read(s)")
        for netuid, r in results.items():
            if r.startswith("error") and any(w in r.lower() for w in RATE_WORDS):
                return self.stop(f"rate limited on subnet {netuid}: {r[:200]}")
        worst = max(own_failures.values(), default=0)
        if worst >= 3:
            return self.stop(f"{worst} failed reads in a row")
        self.state["last_ok_at"] = self.clock()
        self.state["cycles"] = self.state.get("cycles", 0) + 1
        self._save()
        return None
