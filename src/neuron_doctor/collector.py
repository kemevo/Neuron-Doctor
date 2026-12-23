"""The collector: reads subnet snapshots on a schedule and stores them.

It runs forever (``run``), or once (``collect_once``), or walks back through
history on an archive node (``backfill``). A failure on one subnet never stops
the others; it is recorded and retried on the next cycle.
"""

from __future__ import annotations

import json
import logging
import signal
import time
from collections.abc import Callable
from pathlib import Path

from .chain import ChainError, ChainSource
from .models import BLOCK_SECONDS
from .store import Store

log = logging.getLogger(__name__)


class Collector:
    def __init__(
        self,
        source: ChainSource,
        store: Store,
        netuids: list[int],
        *,
        interval_blocks: int = 100,
        with_weights: bool = True,
        heartbeat_path: str | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        on_cycle: Callable[[dict[int, str]], None] | None = None,
    ):
        if not netuids:
            raise ValueError("nothing to collect: no netuids configured")
        self.source = source
        self.store = store
        self.netuids = sorted(set(netuids))
        self.interval_blocks = interval_blocks
        self.with_weights = with_weights
        self.heartbeat_path = heartbeat_path
        self._sleep = sleep
        self._clock = clock
        self._stop = False
        self.on_cycle = on_cycle
        self.consecutive_failures: dict[int, int] = {n: 0 for n in self.netuids}

    def stop(self, *_args) -> None:
        self._stop = True

    def collect_once(self) -> dict[int, str]:
        """One pass over every subnet. Returns {netuid: 'saved'|'duplicate'|'error: …'}."""
        results: dict[int, str] = {}
        for netuid in self.netuids:
            if self._stop:
                break
            started = self._clock()
            try:
                snap = self.source.snapshot(netuid, with_weights=self.with_weights)
                saved = self.store.save(snap)
                self.store.record_run(netuid, started, True, snap.block, None)
                self.consecutive_failures[netuid] = 0
                results[netuid] = "saved" if saved else "duplicate"
                log.info(
                    "netuid %s block %s: %s neurons (%s)",
                    netuid, snap.block, len(snap.neurons), results[netuid],
                )
            except ChainError as exc:
                self.consecutive_failures[netuid] += 1
                self.store.record_run(netuid, started, False, None, str(exc)[:500])
                results[netuid] = f"error: {exc}"
                log.warning("netuid %s: %s", netuid, exc)
        self._heartbeat(results)
        if self.on_cycle is not None:
            try:
                self.on_cycle(results)
            except Exception:  # noqa: BLE001 - monitoring must never stop collection
                log.exception("monitor hook failed")
        return results

    def run(self, max_cycles: int | None = None) -> None:
        """Collect every ``interval_blocks`` until stopped (SIGTERM/SIGINT)."""
        try:
            signal.signal(signal.SIGTERM, self.stop)
            signal.signal(signal.SIGINT, self.stop)
        except ValueError:  # not in the main thread (tests)
            pass
        interval_s = self.interval_blocks * BLOCK_SECONDS
        cycles = 0
        while not self._stop:
            started = self._clock()
            self.collect_once()
            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            # Back off when every subnet keeps failing (node down, network gone).
            worst = max(self.consecutive_failures.values(), default=0)
            delay = interval_s if worst == 0 else min(interval_s, 60.0 * (2 ** min(worst, 4)))
            remaining = delay - (self._clock() - started)
            while remaining > 0 and not self._stop:
                step = min(remaining, 5.0)
                self._sleep(step)
                remaining -= step

    def backfill(
        self,
        netuid: int,
        days: float,
        step_blocks: int | None = None,
        *,
        retries: int = 3,
        retry_wait_s: float = 10.0,
        start_block: int | None = None,
        end_block: int | None = None,
    ) -> int:
        """Read past snapshots from an archive node. Returns how many were saved.

        By default the last ``days`` before the chain head; ``start_block`` and
        ``end_block`` pick a fixed range instead (both included, newest first).
        Each block is retried ``retries`` times; the walk stops at the first
        block the node still cannot serve (state pruned, or no archive
        endpoint), keeping whatever it already saved.
        """
        step = step_blocks or self.interval_blocks
        head = self.source.current_block()
        now = self._clock()
        if end_block is not None:
            top = min(end_block, head)
            start = top - int(days * 86400 / BLOCK_SECONDS)
            if start_block is not None:
                start = start_block
            blocks = range(top, start - 1, -step)
        else:
            start = head - int(days * 86400 / BLOCK_SECONDS)
            blocks = range(head - step, start, -step)
        have = set(self.store.blocks(netuid, start, head))
        saved = 0
        # Newest first, so a pruned node still yields the most recent history.
        for block in blocks:
            if self._stop:
                break
            if block in have:
                continue
            snap = None
            for attempt in range(retries + 1):
                try:
                    snap = self.source.snapshot(netuid, block, with_weights=self.with_weights)
                    break
                except ChainError as exc:
                    if attempt == retries:
                        log.warning(
                            "backfill netuid %s stopped at block %s: %s", netuid, block, exc
                        )
                    else:
                        self._sleep(retry_wait_s)
            if snap is None:
                break
            snap.source = "backfill"
            snap.collected_at = now - (head - snap.block) * BLOCK_SECONDS
            if self.store.save(snap):
                saved += 1
        return saved

    def _heartbeat(self, results: dict[int, str]) -> None:
        if not self.heartbeat_path:
            return
        path = Path(self.heartbeat_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "at": self._clock(),
            "ok": all(v != "error" and not v.startswith("error") for v in results.values()),
            "results": {str(k): v for k, v in results.items()},
        }
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        tmp.replace(path)
