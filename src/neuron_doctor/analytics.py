"""Subnet analytics from the recorded snapshots: when registrations happen.

Each registration is counted once, by its own registration block, and placed
in time by interpolating between the snapshots around that block. A
registration that was evicted again before the next snapshot is never seen,
so busy hours are, if anything, undercounted. An hour counts as observed when
a snapshot falls within it or the gap around it is no longer than twice the
usual interval; unobserved hours are reported apart, never as zero.
"""

from __future__ import annotations

import bisect
import statistics
from typing import Any

from .store import Store

BLOCK_SECONDS = 12
HOUR = 3600


def _clock(times: list[tuple[int, float]]):
    blocks = [b for b, _ in times]

    def at(block: int) -> float:
        i = bisect.bisect_left(blocks, block)
        if i < len(blocks) and blocks[i] == block:
            return times[i][1]
        if 0 < i < len(blocks):
            (b0, t0), (b1, t1) = times[i - 1], times[i]
            return t0 + (t1 - t0) * (block - b0) / (b1 - b0)
        b0, t0 = times[0] if i == 0 else times[-1]
        return t0 + (block - b0) * BLOCK_SECONDS

    return at


def registration_hours(store: Store, netuid: int) -> dict[str, Any]:
    """Registrations per UTC hour over the recorded range, with observed hours marked."""
    times = store.snapshot_times(netuid)
    if len(times) < 2:
        return {"netuid": netuid, "hours": [], "note": "Not enough snapshots yet."}
    at = _clock(times)
    first, last = times[0], times[-1]
    regs = store.registrations(netuid, first[0], last[0])
    start = int(first[1] // HOUR) * HOUR
    end = int(last[1] // HOUR) * HOUR
    n_hours = (end - start) // HOUR + 1
    counts = [0] * n_hours
    for _hk, block in regs:
        h = int((at(block) - start) // HOUR)
        if 0 <= h < n_hours:
            counts[h] += 1
    gaps = [b[1] - a[1] for a, b in zip(times, times[1:], strict=False)]
    usual = statistics.median(gaps)
    observed = [False] * n_hours
    for (_, t0), (_, t1) in zip(times, times[1:], strict=False):
        if t1 - t0 > 2 * usual:
            continue  # a collector gap: the hours inside it were not watched
        for h in range(int((t0 - start) // HOUR), int((t1 - start) // HOUR) + 1):
            if 0 <= h < n_hours:
                observed[h] = True
    seen = [c for c, o in zip(counts, observed, strict=True) if o]
    mean = statistics.fmean(seen) if seen else 0.0
    burst_at = max(3, round(3 * mean))
    hours = [{"t": start + i * HOUR, "registrations": c, "observed": o,
              "burst": o and c >= burst_at}
             for i, (c, o) in enumerate(zip(counts, observed, strict=True))]
    return {
        "netuid": netuid,
        "from": start, "to": end + HOUR,
        "registrations": sum(counts),
        "observed_hours": sum(observed), "total_hours": n_hours,
        "mean_per_observed_hour": round(mean, 2),
        "burst_threshold": burst_at,
        "bursts": sum(1 for h in hours if h["burst"]),
        "snapshot_interval_minutes": round(usual / 60, 1),
        "hours": hours,
        "method": ("Each registration counted once by its registration block, placed in time "
                   "between the snapshots around it. Registrations evicted before the next "
                   "snapshot are not seen. Hours inside a collector gap are unobserved, not zero. "
                   f"A burst is an observed hour with at least {burst_at} registrations "
                   "(three times the hourly mean, at least 3)."),
    }
