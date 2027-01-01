"""Health checks for one hotkey on one subnet.

Each check returns a :class:`Finding` that carries the exact values it rests
on (block, value, threshold). Thresholds are named constants so the README,
the tests and the report all agree on them.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .models import BLOCK_SECONDS, NeuronRecord, SubnetSnapshot
from .risk import BLOCKS_PER_DAY, assess, rank_when_immunity_ends
from .subnet_notes import advice

CRITICAL, WARN, INFO = "critical", "warn", "info"

IMMUNITY_WARN_BLOCKS = BLOCKS_PER_DAY  # warn when less than ~1 day of immunity is left
EVICTION_WARN_RANK = 3  # warn when among the next 3 to be evicted ...
EVICTION_WARN_FRACTION = 0.02  # ... or in the bottom 2% of candidates
EVICTION_WARN_HOURS = 2.0  # ... or expected to be evicted within this many hours (tuned by replay)
EVICTION_CRITICAL_HOURS = 1.0
LOW_INCENTIVE_RATIO = 0.25  # incentive below 25% of the miner median
# A miner earns nothing until validators include it in their weights, which on
# watched subnets took up to about 1.5 h (sn13, 24 Dec 2026: 88 min). Within this
# many blocks of registering, zero incentive is a note, not an alert.
NEW_MINER_GRACE_BLOCKS = 750  # 2.5 h at 12 s a block
DEFAULT_ACTIVITY_CUTOFF = 5000  # blocks; used when the subnet does not report one
STALE_WEIGHTS_FRACTION = 0.5  # warn at half the activity cutoff
VTRUST_GAP = 0.2  # warn when VTrust is this far below the validator median

SCORE_PENALTY = {CRITICAL: 40, WARN: 15, INFO: 0}
# Findings about the eviction line rather than the neuron itself.
LINE_CODES = frozenset({"EVICTION_RISK", "IMMUNITY_ENDING"})


@dataclass
class Finding:
    code: str
    severity: str
    title: str
    evidence: dict[str, Any] = field(default_factory=dict)
    suggestion: str = ""


@dataclass
class HealthReport:
    netuid: int
    hotkey: str
    block: int
    role: str
    uid: int | None
    findings: list[Finding]
    metrics: dict[str, Any]

    @property
    def score(self) -> int:
        """Heuristic 0-100: 100 minus 40 per critical and 15 per warning finding."""
        return max(0, 100 - sum(SCORE_PENALTY[f.severity] for f in self.findings))

    @property
    def operational_score(self) -> int:
        """Health of the neuron itself: ``score`` without the eviction-line findings.

        A miner can run correctly and still be next in line, because the line
        is decided by emission relative to everyone else, so the two are shown
        apart everywhere: operational health here, the line in ``eviction_risk``.
        """
        return max(0, 100 - sum(SCORE_PENALTY[f.severity] for f in self.findings
                                if f.code not in LINE_CODES))

    @property
    def eviction_risk(self) -> dict[str, Any]:
        """Where the neuron stands in the eviction line, as one level.

        critical / warn: an eviction warning is open with that severity;
        watch: in the first tenth of the line without a warning;
        low: further back; immune: still protected; evicted: seen registered
        earlier and gone now; not_registered: not on the subnet in the data.
        """
        m = self.metrics or {}
        f = next((f for f in self.findings if f.code == "EVICTION_RISK"), None)
        rank, cands = m.get("eviction_rank"), m.get("eviction_candidates")
        if self.uid is None:
            gone = next((f for f in self.findings if f.code == "NOT_REGISTERED"), None)
            seen = gone.evidence.get("last_seen_block") if gone is not None else None
            level = "evicted" if seen else "not_registered"
        elif f is not None:
            level = f.severity if f.severity in (CRITICAL, WARN) else "watch"
        elif not rank:
            level = "immune"
        elif cands and rank <= max(3, cands // 10):
            level = "watch"
        else:
            level = "low"
        return {"level": level, "rank": rank, "candidates": cands,
                "eta_hours": m.get("eviction_eta_hours"),
                "reason": f.title if f is not None else None}

    @property
    def worst(self) -> str:
        for level in (CRITICAL, WARN, INFO):
            if any(f.severity == level for f in self.findings):
                return level
        return "ok"


def infer_role(n: NeuronRecord, requested: str = "auto") -> str:
    if requested in {"miner", "validator"}:
        return requested
    if n.validator_permit or (n.dividends > 0 and n.incentive == 0):
        return "validator"
    return "miner"


def _median(values: Sequence[float]) -> float:
    return statistics.median(values) if values else 0.0


def activity_cutoff(snap: SubnetSnapshot) -> int:
    value = snap.hyperparams.get("activity_cutoff")
    try:
        return int(value) if value else DEFAULT_ACTIVITY_CUTOFF
    except (TypeError, ValueError):
        return DEFAULT_ACTIVITY_CUTOFF


def check(
    snap: SubnetSnapshot,
    hotkey: str,
    *,
    role: str = "auto",
    history: Sequence[SubnetSnapshot] = (),
    order: list[NeuronRecord] | None = None,
    rate: float | None = None,
) -> HealthReport:
    findings: list[Finding] = []
    n = snap.by_hotkey(hotkey)
    risk = assess(snap, hotkey, history, order=order, rate=rate)
    if n is None:
        last_seen = None
        for s in sorted(history, key=lambda s: s.block, reverse=True):
            if s.by_hotkey(hotkey) is not None:
                last_seen = s.block
                break
        if last_seen is not None:
            # Seen registered in an earlier snapshot and gone now: on Bittensor that
            # means a new registration took its UID.
            gone_by = min((s.block for s in history if s.block > last_seen), default=snap.block)
            finding = Finding(
                "NOT_REGISTERED", CRITICAL,
                f"Evicted: last seen registered at block {last_seen}, gone by block {gone_by}",
                {"block": snap.block, "last_seen_block": last_seen, "gone_by_block": gone_by},
                "A new registration took its UID. Register again only after fixing why "
                "its emission was the lowest, or it will be evicted again once immunity ends.",
            )
        else:
            finding = Finding(
                "NOT_REGISTERED", CRITICAL, "Hotkey is not registered on this subnet",
                {"block": snap.block, "last_seen_block": None},
                "It is not registered in the recorded data. If it was registered before "
                "the recording started, it was evicted.",
            )
        findings.append(finding)
        return HealthReport(snap.netuid, hotkey, snap.block, role, None, findings, {})

    role = infer_role(n, role)
    miners = [m for m in snap.neurons if not m.validator_permit]
    validators = [v for v in snap.neurons if v.validator_permit]
    metrics: dict[str, Any] = {
        "uid": n.uid,
        "incentive": n.incentive,
        "dividends": n.dividends,
        "emission_rao": n.emission_rao,
        "validators_weighting": n.w_in_count,
        "immunity_blocks_left": risk.immunity_blocks_left,
        "eviction_rank": risk.rank,
        "eviction_candidates": risk.candidates,
        "registrations_per_day": round(risk.registrations_per_day, 2),
        "eviction_eta_hours": round(risk.eta_hours, 2) if risk.eta_hours else None,
        "subnet_full": risk.subnet_full,
    }

    # --- registration, immunity, eviction (miners and validators alike) ----
    if risk.immune and risk.immunity_blocks_left < IMMUNITY_WARN_BLOCKS:
        findings.append(
            Finding(
                "IMMUNITY_ENDING",
                WARN,
                "Immunity ends in less than a day",
                {
                    "block": snap.block,
                    "registered_at": n.block_at_registration,
                    "immunity_period": snap.immunity_period,
                    "blocks_left": risk.immunity_blocks_left,
                },
                "After immunity the lowest-emission neuron is evicted first; make sure "
                "this one is earning before then.",
            )
        )
    # Immunity about to end on a neuron that would then be at the front of the
    # line: on busy subnets these go within minutes of their immunity running out.
    if risk.immune and risk.subnet_full:
        hours_left = risk.immunity_blocks_left * BLOCK_SECONDS / 3600
        if hours_left <= EVICTION_WARN_HOURS:
            rank_end, cands = rank_when_immunity_ends(snap, n.uid)
            metrics["rank_when_immunity_ends"] = rank_end
            metrics["candidates_when_immunity_ends"] = cands
            limit = max(EVICTION_WARN_RANK, int(cands * EVICTION_WARN_FRACTION))
            if rank_end is not None and rank_end <= limit:
                findings.append(
                    Finding(
                        "EVICTION_RISK",
                        CRITICAL if hours_left <= EVICTION_CRITICAL_HOURS else WARN,
                        f"Immunity ends in about {hours_left:.1f} h, and it would then be "
                        f"number {rank_end} in line to be evicted",
                        {
                            "block": snap.block,
                            "immunity_blocks_left": risk.immunity_blocks_left,
                            "rank_when_immunity_ends": rank_end,
                            "threshold_rank": limit,
                            "threshold_hours": EVICTION_WARN_HOURS,
                            "candidates": cands,
                            "emission_rao": n.emission_rao,
                            "registrations_per_day": round(risk.registrations_per_day, 2),
                        },
                        "Neurons at the front of the line are evicted as soon as their "
                        "immunity runs out. Raise this neuron's emission before then or "
                        "expect deregistration.",
                    )
                )
    if risk.rank is not None and risk.subnet_full:
        limit = max(EVICTION_WARN_RANK, int(risk.candidates * EVICTION_WARN_FRACTION))
        eta = risk.eta_hours
        if risk.rank <= limit or (eta is not None and eta <= EVICTION_WARN_HOURS):
            soon = eta is not None and eta <= EVICTION_CRITICAL_HOURS
            when = f" (about {eta:.1f} h at the current registration rate)" if eta else ""
            findings.append(
                Finding(
                    "EVICTION_RISK",
                    CRITICAL if soon or risk.rank == 1 else WARN,
                    f"Number {risk.rank} in line to be evicted{when}",
                    {
                        "block": snap.block,
                        "rank": risk.rank,
                        "threshold_rank": limit,
                        "threshold_hours": EVICTION_WARN_HOURS,
                        "candidates": risk.candidates,
                        "emission_rao": n.emission_rao,
                        "registrations_per_day": round(risk.registrations_per_day, 2),
                        "eta_hours": round(risk.eta_hours, 2) if risk.eta_hours else None,
                    },
                    "The next registrations evict the lowest-emission non-immune neurons. "
                    "Raise this neuron's emission or expect deregistration.",
                )
            )

    if role == "miner":
        incentives = [m.incentive for m in miners]
        med = _median(incentives)
        metrics["miner_median_incentive"] = med
        age = snap.block - n.block_at_registration if n.block_at_registration else None
        # Within the grace period after registering, zero or low incentive and no
        # validator weights are expected: they become info notes, which never alert.
        new_miner = age is not None and 0 <= age < NEW_MINER_GRACE_BLOCKS
        minutes = round(age * BLOCK_SECONDS / 60) if new_miner else None
        grace = {"blocks_since_registration": age, "grace_blocks": NEW_MINER_GRACE_BLOCKS}
        if n.incentive == 0 and med > 0 and new_miner:
            findings.append(
                Finding(
                    "NEW_MINER_NO_INCENTIVE_YET",
                    INFO,
                    f"Registered {minutes} min ago: no incentive yet, which is normal at first",
                    {"block": snap.block, "incentive": 0.0, "miner_median": round(med, 6),
                     **grace},
                    "A new miner earns nothing until validators include it in their weights, "
                    "which usually takes one or two weight-setting rounds. If it still earns "
                    "nothing 2.5 hours after registering, check that it is running, reachable "
                    "and on the subnet's current code version.",
                )
            )
        elif n.incentive == 0 and med > 0:
            findings.append(
                Finding(
                    "ZERO_INCENTIVE",
                    CRITICAL,
                    "Earning no incentive while other miners do",
                    {"block": snap.block, "incentive": 0.0, "miner_median": round(med, 6)},
                    "Validators are scoring this miner at zero. Check that it is running, "
                    "reachable and on the subnet's current code version.",
                )
            )
        elif med > 0 and n.incentive < LOW_INCENTIVE_RATIO * med and new_miner:
            findings.append(
                Finding(
                    "NEW_MINER_LOW_INCENTIVE_YET",
                    INFO,
                    f"Registered {minutes} min ago: incentive still low, which is normal at first",
                    {"block": snap.block, "incentive": round(n.incentive, 6),
                     "miner_median": round(med, 6), "ratio": round(n.incentive / med, 3),
                     "threshold_ratio": LOW_INCENTIVE_RATIO, **grace},
                    "A new miner's incentive builds up as validators score it over a few "
                    "weight-setting rounds. If it is still far below the median 2.5 hours "
                    "after registering, compare its output with the subnet's top miners.",
                )
            )
        elif med > 0 and n.incentive < LOW_INCENTIVE_RATIO * med:
            findings.append(
                Finding(
                    "LOW_INCENTIVE",
                    WARN,
                    "Incentive far below the subnet median",
                    {
                        "block": snap.block,
                        "incentive": round(n.incentive, 6),
                        "miner_median": round(med, 6),
                        "ratio": round(n.incentive / med, 3),
                        "threshold_ratio": LOW_INCENTIVE_RATIO,
                    },
                    "Compare your miner's output with the subnet's top miners and its "
                    "latest release notes.",
                )
            )
        weighted_peers = sum(1 for m in miners if (m.w_in_count or 0) > 0)
        if n.w_in_count == 0 and weighted_peers > 0 and new_miner:
            findings.append(
                Finding(
                    "NEW_MINER_NO_WEIGHTS_YET",
                    INFO,
                    f"Registered {minutes} min ago: no validator weights yet, "
                    "which is normal at first",
                    {"block": snap.block, "validators_weighting": 0,
                     "miners_with_weights": weighted_peers,
                     "permitted_validators": len(validators), **grace},
                    "Validators add a new miner to their weights at their next weight-setting "
                    "round. If none weights it 2.5 hours after registering, check the axon port "
                    "from outside and the miner's logs for rejected requests.",
                )
            )
        elif n.w_in_count == 0 and weighted_peers > 0:
            findings.append(
                Finding(
                    "NO_VALIDATOR_WEIGHTS",
                    CRITICAL,
                    "No validator is setting weight on this miner",
                    {
                        "block": snap.block,
                        "validators_weighting": 0,
                        "miners_with_weights": weighted_peers,
                        "permitted_validators": len(validators),
                    },
                    "Validators cannot reach or do not accept this miner. Check the axon "
                    "port from outside and the miner's logs for rejected requests.",
                )
            )
        if n.axon is None:
            findings.append(
                Finding(
                    "AXON_NOT_SERVED",
                    WARN,
                    "No axon endpoint is published on chain",
                    {"block": snap.block, "axon": None},
                    "Start the miner so it serves its axon (IP and port) to the chain.",
                )
            )
    else:
        cutoff = activity_cutoff(snap)
        since = snap.block - n.last_update
        metrics["blocks_since_weights"] = since
        metrics["activity_cutoff"] = cutoff
        if since > cutoff:
            findings.append(
                Finding(
                    "WEIGHTS_INACTIVE",
                    CRITICAL,
                    "Weights older than the subnet's activity cutoff",
                    {"block": snap.block, "last_update": n.last_update,
                     "blocks_since": since, "activity_cutoff": cutoff},
                    "The chain now treats this validator as inactive. Restart the "
                    "validator and check its weight-setting logs.",
                )
            )
        elif since > STALE_WEIGHTS_FRACTION * cutoff:
            findings.append(
                Finding(
                    "WEIGHTS_STALE",
                    WARN,
                    "Weights have not been set for a while",
                    {"block": snap.block, "last_update": n.last_update,
                     "blocks_since": since, "threshold": int(STALE_WEIGHTS_FRACTION * cutoff)},
                    "Check that the validator loop is running and can submit extrinsics.",
                )
            )
        if not n.validator_permit:
            findings.append(
                Finding(
                    "NO_VALIDATOR_PERMIT",
                    WARN,
                    "No validator permit: weights from this hotkey do not count",
                    {"block": snap.block, "validator_permit": False},
                    "Permits go to the top-staked neurons; more stake is needed.",
                )
            )
        vtrusts = [v.vtrust for v in validators if v.vtrust is not None]
        if n.vtrust is not None and vtrusts:
            med = _median(vtrusts)
            metrics["vtrust"] = n.vtrust
            metrics["validator_median_vtrust"] = med
            if n.vtrust < med - VTRUST_GAP:
                findings.append(
                    Finding(
                        "LOW_VTRUST",
                        WARN,
                        "VTrust well below other validators",
                        {"block": snap.block, "vtrust": round(n.vtrust, 3),
                         "validator_median": round(med, 3), "gap_threshold": VTRUST_GAP},
                        "Your weights disagree with consensus; check scoring code and "
                        "that you run the subnet's current validator version.",
                    )
                )

    for f in findings:  # advice text only: codes, severities and evidence are unchanged
        f.suggestion = advice(snap.netuid, f.code, f.suggestion)
    return HealthReport(snap.netuid, hotkey, snap.block, role, n.uid, findings, metrics)
