"""Chain verification: how the eviction model compares with the chain.

Three separate checks, never mixed, each with its own period and source:

1. ``rule``: the model's rule beside subtensor's ``get_neuron_to_prune``, read at
   the commit below, and the chain parameters read on 25 Dec 2026.
2. ``observed``: every UID change in the recording, run through ``audit``, with
   the block range it covers.
3. ``code``: the rule before 25 Dec 2026 beside today's on every full snapshot of
   the same recording. This checks a code change; it is not a chain check.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Iterable

from .audit import audit
from .models import NeuronRecord, SubnetSnapshot
from .risk import eviction_order, immunity_left
from .store import Store

REFERENCE = {
    "repository": "RaoFoundation/subtensor",
    "commit": "2e576278b0119f3d7dd2596228895d2b04681122",
    "file": "pallets/subtensor/src/subnets/registration.rs",
    "function": "get_neuron_to_prune",
    "read_via": "bittensor.com code view, which names the commit it was built from",
}

RULES = [
    ("Key", "the Emission value of each UID", "emission from the metagraph", "same"),
    ("Ties", "older registration block, then lower UID", "same", "same"),
    ("Immunity", "immune while block - registered_at < immunity_period", "same", "same"),
    ("Validators", "no special treatment", "in the line like any neuron", "same"),
    ("Owner-immune", "owner hotkey first, then the owner coldkey's oldest registrations, "
     "ImmuneOwnerUidsLimit in all", "same", "same since 25 Dec 2026 (was: highest emission)"),
    ("Few non-immune left", "with MinNonImmuneUids or fewer non-immune left, the "
     "lowest-emission immune neuron goes", "same",
     "same since 25 Dec 2026 (was: only when none was left)"),
    ("No candidate", "nobody goes; the registration fails (NoNeuronIdAvailable)", "empty line",
     "same since 26 Dec 2026 (was: the non-immune ones)"),
]

# Read once from the chain at block 9801902 (25 Dec 2026) on the eight watched subnets,
# and at block 9816762 (27 Dec 2026) on the six added on 31 Dec: the same values.
PARAMETERS = {"block": 9801902, "subnets": [13, 32, 44, 61, 80, 101, 102, 114],
              "MinNonImmuneUids": 10, "ImmuneOwnerUidsLimit": 1,
              "added": {"block": 9816762, "subnets": [24, 45, 68, 79, 120, 142],
                        "MinNonImmuneUids": 10, "ImmuneOwnerUidsLimit": 1}}

# UID changes that looked like evictions inside immunity on subnet 61; each was a
# HotkeySwappedOnSubnet event at this block, read from an archive node on 25 Dec 2026.
SWAPS_CONFIRMED = [
    {"netuid": 61, "uid": 184, "block": 9690284}, {"netuid": 61, "uid": 210, "block": 9692008},
    {"netuid": 61, "uid": 234, "block": 9692033}, {"netuid": 61, "uid": 24, "block": 9692038},
    {"netuid": 61, "uid": 63, "block": 9692041}, {"netuid": 61, "uid": 192, "block": 9692044},
    {"netuid": 61, "uid": 199, "block": 9749254},
]

CONSISTENCY = {
    "test": "tests/test_rank_consistency.py",
    "surfaces": ["home page", "diagnosis", "eviction line", "survival simulator", "Timeline",
                 "Telegram daily report", "CLI", "MCP", "Prometheus", "API"],
}


def rule_before_25_dec(snap: SubnetSnapshot) -> list[NeuronRecord]:
    """The eviction order as computed until 25 Dec 2026, kept for the code check."""
    protected: set[int] = set()
    owner = snap.by_hotkey(snap.owner_hotkey) if snap.owner_hotkey else None
    if owner is not None:
        protected.add(owner.uid)
    limit = max(snap.owner_immune_limit, 0)
    if limit and snap.owner_coldkey:
        mine = sorted((n for n in snap.neurons
                       if n.coldkey == snap.owner_coldkey and n.uid not in protected),
                      key=lambda n: -n.emission_rao)
        for n in mine[: max(0, limit - len(protected))]:
            protected.add(n.uid)
    pool = [n for n in snap.neurons if n.uid not in protected]
    cands = [n for n in pool if immunity_left(n, snap) == 0] or pool
    return sorted(cands, key=lambda n: (n.emission_rao, n.block_at_registration, n.uid))


def _subnet(snapshots: Iterable[SubnetSnapshot]) -> tuple[dict, dict]:
    code = Counter()
    blocks: list[int] = []

    def watched():
        for snap in snapshots:
            blocks.append(snap.block)
            if snap.is_full:
                code["full_snapshots"] += 1
                if ([n.uid for n in eviction_order(snap)]
                        != [n.uid for n in rule_before_25_dec(snap)]):
                    code["line_differs"] += 1
            yield snap

    res = audit(watched())
    s = res.summary()
    unexplained = [c for c in res.checks if c.category == "immune_evicted"]
    observed = {
        "netuid": res.netuid, "first_block": min(blocks), "last_block": max(blocks),
        "snapshots": len(blocks), "uid_changes": s["uid_changes"],
        "hotkey_swaps": s["hotkey_swaps"], "evictions": s["deregistrations"],
        "validators_evicted": s["validators_evicted"], "by_category": s["by_category"],
        "rank_when_last_seen_not_immune": s["rank_when_last_seen_not_immune"],
        "unexplained": len(unexplained),
    }
    return observed, {"netuid": res.netuid, **code}


def verify(store: Store) -> dict:
    observed, code = [], []
    for netuid in store.netuids():
        if not store.blocks(netuid):
            continue
        o, c = _subnet(store.iter_snapshots(netuid))
        observed.append(o)
        code.append(c)

    def total(rows, key):
        return sum(r.get(key, 0) for r in rows)

    ranks = Counter()
    for o in observed:
        ranks.update(o["rank_when_last_seen_not_immune"])
    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "rule": {"reference": REFERENCE, "rules": [dict(zip(
            ("aspect", "chain", "neuron_doctor", "status"), r, strict=True)) for r in RULES],
            "parameters": PARAMETERS},
        "observed": {
            "subnets": observed,
            "totals": {k: total(observed, k) for k in (
                "snapshots", "uid_changes", "hotkey_swaps", "evictions", "validators_evicted",
                "unexplained")} | {"rank_when_last_seen_not_immune": dict(ranks)},
            "hotkey_swaps_confirmed_on_chain": SWAPS_CONFIRMED,
        },
        "code": {"subnets": code, "totals": {
            "full_snapshots": total(code, "full_snapshots"),
            "line_differs": total(code, "line_differs")}, "consistency": CONSISTENCY},
    }
