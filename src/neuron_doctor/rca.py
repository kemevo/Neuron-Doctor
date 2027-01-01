"""Evidence-based root cause analysis.

Answers "why did this hotkey's earnings change?" by comparing the current
snapshot with the hotkey's own recent past and with the subnet as a whole.
Each cause lists the evidence it rests on; a cause with no evidence is never
reported, and confidence is simply how many independent pieces agree
(1 = low, 2 = medium, 3+ = high). The tool cannot see the operator's server,
so it names only what the chain shows ("no validator weights"), never what it
cannot ("your process crashed").
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .health import HealthReport, check, infer_role
from .models import BLOCK_SECONDS, SubnetSnapshot
from .risk import eviction_order, registrations_per_day
from .subnet_notes import advice
from .subnet_notes import explanation as subnet_explanation

GENERIC_NOT_WEIGHTING = ("Usually validators cannot reach the miner, it answers with errors, "
                         "or it runs an outdated version.")

BASELINE_HOURS = 24.0
CHANGE_WINDOW_HOURS = 24.0
# Root cause rules, version 2 (26 Dec 2026). The subnet-wide cause is judged from
# the subnet's total miner emission and this miner's share of it, never from the
# median miner alone (a median falls when emission concentrates on a few miners).
RCA_VERSION = "2026-12-26.v3"
RCA_THRESHOLDS = {
    "own_drop_pct": -20.0,        # a drop worth explaining
    "total_drop_pct": -20.0,      # the subnet's total miner emission fell this much
    "share_held_ratio": 0.8,      # share now / share before at or above this: held
    "concentration_top10_rise": 0.10,   # top-10 share rose by at least 10 points
    "concentration_hhi_ratio": 2.0,     # and normalised HHI at least doubled
    "concentration_hhi_min": 0.01,      # to at least this
}


@dataclass
class Evidence:
    """One measured value behind a cause.

    ``reference`` is what the value is compared with, and ``reference_kind``
    says what that is: an earlier value of the same thing ("before"), the
    alert threshold ("threshold"), the subnet's median ("subnet median") or
    another named comparison. Front ends must label it with the kind, never
    assume it is an earlier value.
    """

    what: str
    block: int
    value: Any
    reference: Any = None
    reference_kind: str | None = None
    # How the value is known, apart from how sure the cause is (its confidence):
    # on-chain (read as stored at that block), calculated (worked out exactly from
    # on-chain values), estimated (a projection from recent history).
    evidence_type: str | None = None

    def __post_init__(self):
        if self.reference is not None and self.reference_kind is None:
            self.reference_kind = "before"
        if self.evidence_type is None:
            self.evidence_type = evidence_type(self.what)


ESTIMATED = ("estimated", "hours to eviction")
CALCULATED = ("rank", "median", "share", "change %", "blocks since", "blocks of immunity",
              "validators weighting", "validators setting weight")


def evidence_type(what: str) -> str:
    w = what.lower()
    if any(k in w for k in ESTIMATED):
        return "estimated"
    if any(k in w for k in CALCULATED):
        return "calculated"
    return "on-chain"


@dataclass
class Cause:
    code: str
    title: str
    explanation: str
    fix: str
    evidence: list[Evidence] = field(default_factory=list)

    @property
    def confidence(self) -> str:
        n = len(self.evidence)
        return "high" if n >= 3 else "medium" if n == 2 else "low"


@dataclass
class MinerPool:
    """The subnet's miner emission at one snapshot, for the miners other than the
    subnet owner.

    ``share`` is each UID's on-chain incentive: its share of what the subnet pays
    miners, validators that also mine included. UIDs of the subnet owner's coldkey
    are left out of the pool: the chain pays them no incentive and burns it (or
    recycles it, per the subnet's RecycleOrBurn setting; subtensor
    distribute_dividends_and_incentives). On subnet 13 that is about 70% of the
    incentive at nearly every snapshot, on subnet 32 all of it for 32 snapshots
    from block 9,763,316; the chain's own MinerBurned value matches ``owner_share``
    to within a point. ``total`` is the pay per epoch in rao that goes to the other
    miners, derived from chain data: emission / incentive, median, over UIDs that
    earn incentive and no dividends (median spread under 1%; UIDs with very small
    incentive differ more, because incentive is stored in steps of 1/65535), times the
    part of incentive that is not burned. It is None when no such UID exists, so
    the total cannot be read; 0 when only the owner's UIDs earn incentive.
    """

    total: float | None
    share: dict[int, float]
    paid: int
    top10: float | None
    hhi: float | None
    hhi_norm: float | None
    owner_share: float | None = None


def _owner_uids(snap: SubnetSnapshot) -> set[int]:
    return {n.uid for n in snap.neurons
            if (snap.owner_coldkey and n.coldkey == snap.owner_coldkey)
            or (snap.owner_hotkey and n.hotkey == snap.owner_hotkey)}


def miner_pool(snap: SubnetSnapshot) -> MinerPool:
    inc = {n.uid: float(n.incentive) for n in snap.neurons}
    s = sum(inc.values())
    if s <= 0:
        return MinerPool(0.0 if snap.neurons else None, {u: 0.0 for u in inc}, 0, None, None,
                         None, None)
    owners = _owner_uids(snap)
    owner_share = sum(inc[u] for u in owners) / s
    others = sum(v for u, v in inc.items() if u not in owners)
    share = {u: (v / s if u in owners else (v / others if others > 0 else 0.0))
             for u, v in inc.items()}
    pure = [n.emission_rao / n.incentive for n in snap.neurons
            if n.incentive > 0 and n.dividends == 0]
    total = statistics.median(pure) * (1 - owner_share) if pure else None
    if others <= 0:
        return MinerPool(0.0, share, 0, None, None, None, owner_share)
    top = sorted((v for u, v in share.items() if u not in owners), reverse=True)
    hhi = sum(x * x for x in top)
    size = max(len(top), (snap.max_uids or 0) - len(owners))
    norm = (hhi - 1 / size) / (1 - 1 / size) if size > 1 else 1.0
    return MinerPool(total, share, sum(1 for v in top if v > 0), sum(top[:10]), hhi,
                     max(norm, 0.0), owner_share)


def _median(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


@dataclass
class Diagnosis:
    netuid: int
    hotkey: str
    block: int
    role: str
    health: HealthReport
    own_change_pct: float | None
    subnet_change_pct: float | None
    causes: list[Cause]
    change_hours: float | None = None
    # Findings that describe the subnet around the drop but are not causes of it
    # (emission concentrating, no comparable subnet data). Never sent as a cause.
    context: list[Cause] = field(default_factory=list)
    subnet: dict | None = None  # the miner-pool figures the subnet-wide check used
    rca_version: str = RCA_VERSION

    @property
    def headline(self) -> str:
        risk = self.health.eviction_risk["level"]
        if self.health.uid is None:
            # Nothing to score once it is gone; say what happened instead.
            gone = next((f for f in self.health.findings if f.code == "NOT_REGISTERED"), None)
            return gone.title if gone is not None else "not registered on this subnet"
        parts = [f"operational health {self.health.operational_score}/100",
                 f"eviction risk {risk}"]
        span = f"{self.change_hours:.0f}h" if self.change_hours else "24h"
        if self.own_change_pct is not None:
            parts.append(f"your emission {self.own_change_pct:+.0f}% in {span}")
        if self.subnet_change_pct is not None:
            parts.append(f"subnet miner emission {self.subnet_change_pct:+.0f}%")
        return ", ".join(parts)


def _blocks(hours: float) -> int:
    return int(hours * 3600 / BLOCK_SECONDS)


def _pct(now: float, before: float) -> float | None:
    if before <= 0:
        return None
    return (now - before) / before * 100.0


def _window(history: Sequence[SubnetSnapshot], start: int, end: int) -> list[SubnetSnapshot]:
    return [s for s in history if start <= s.block <= end]


def diagnose(
    snap: SubnetSnapshot, hotkey: str, history: Sequence[SubnetSnapshot], *, role: str = "auto",
    rate: float | None = None,
) -> Diagnosis:
    """``rate`` (registrations per day) overrides the one worked out from ``history``,
    so callers that already have it give the same answer everywhere."""
    history = sorted([s for s in history if s.block < snap.block], key=lambda s: s.block)
    report = check(
        snap, hotkey, role=role, history=history + [snap], order=eviction_order(snap),
        rate=rate if rate is not None else registrations_per_day(history + [snap]),
    )
    n = snap.by_hotkey(hotkey)
    causes: list[Cause] = []

    if n is None:
        return Diagnosis(snap.netuid, hotkey, snap.block, role, report, None, None, causes)

    role = infer_role(n, role)
    end = snap.block - _blocks(CHANGE_WINDOW_HOURS)
    base_snaps = _window(history, end - _blocks(BASELINE_HOURS), end)
    if not base_snaps and len(history) >= 3:
        # Less than a day recorded: compare with the oldest third we have.
        base_snaps = history[: max(1, len(history) // 3)]
    change_hours = (
        (snap.block - base_snaps[-1].block) * BLOCK_SECONDS / 3600 if base_snaps else None
    )
    own_all = [b.by_hotkey(hotkey) for b in base_snaps]
    own_all = [r for r in own_all if r is not None]
    # Only this registration counts as its own history; an earlier life of the
    # same hotkey (evicted, then registered again) is a different neuron.
    own_base = [r for r in own_all
                if r.uid == n.uid and r.block_at_registration == n.block_at_registration]
    earlier_life = [r for r in own_all
                    if r.uid != n.uid or r.block_at_registration != n.block_at_registration]
    if not earlier_life:
        for b in history:
            r = b.by_hotkey(hotkey)
            if r is not None and (r.uid != n.uid
                                  or r.block_at_registration != n.block_at_registration):
                earlier_life.append(r)
                break

    own_change = subnet_change = None
    if own_base:
        own_change = _pct(n.emission_rao, statistics.median(r.emission_rao for r in own_base))

    findings = {f.code: f for f in report.findings}
    t = RCA_THRESHOLDS
    context: list[Cause] = []

    # 1. The subnet as a whole: total miner emission, this miner's share of it, and
    # how concentrated it is, now against the baseline day.
    pool = miner_pool(snap)
    base_pools = [(b, miner_pool(b)) for b in base_snaps]
    total0 = _median(p.total for _b, p in base_pools)
    own_blocks = {b.block for b in base_snaps
                  if (r := b.by_uid(n.uid)) is not None
                  and r.block_at_registration == n.block_at_registration}
    share0 = _median(p.share.get(n.uid) for b, p in base_pools if b.block in own_blocks)
    share_now = pool.share.get(n.uid)
    share_ratio = (share_now / share0) if share0 and share_now is not None else None
    if pool.total is not None and total0:
        subnet_change = _pct(pool.total, total0)
    subnet_info = {
        "total_miner_emission": pool.total, "total_miner_emission_before": total0,
        "total_change_pct": round(subnet_change, 1) if subnet_change is not None else None,
        "share": share_now, "share_before": share0,
        "share_ratio": round(share_ratio, 3) if share_ratio is not None else None,
        "top10_share": pool.top10, "top10_share_before": _median(p.top10 for _b, p in base_pools),
        "hhi_norm": pool.hhi_norm, "hhi_norm_before": _median(p.hhi_norm for _b, p in base_pools),
        "paid_miners": pool.paid, "paid_miners_before": _median(p.paid for _b, p in base_pools),
        "owner_share": pool.owner_share,
        "owner_share_before": _median(p.owner_share for _b, p in base_pools),
    }
    dropped = own_change is not None and own_change < t["own_drop_pct"]
    if dropped and (pool.total is None or not total0 or share0 is None):
        context.append(Cause(
            "SUBNET_COMPARISON_UNAVAILABLE",
            "The subnet-wide comparison could not be made",
            "The subnet's total miner emission or this miner's earlier share could not be "
            "read for both times, so whether the whole subnet fell is not known.",
            "Judge from the other findings.",
            [Evidence("total miner emission now (rao)", snap.block, pool.total),
             Evidence("total miner emission before (rao, median)",
                      base_snaps[-1].block if base_snaps else snap.block, total0)],
        ))
    elif dropped and pool.total == 0:
        by_owner = (pool.owner_share or 0) > 0.99
        causes.append(Cause(
            "SUBNET_WIDE_DROP",
            "All miner incentive went to the subnet owner's UIDs" if by_owner
            else "The subnet paid no miner emission at this snapshot",
            ("In the subnet's latest epoch at this snapshot, all of the incentive went to "
             "the subnet owner's UIDs. The chain does not pay those UIDs: it burns that "
             "emission or recycles it, depending on the subnet's RecycleOrBurn setting. "
             "Every other miner earned nothing at once. This is the subnet, not this "
             "miner.") if by_owner else
            ("No miner earned incentive at this snapshot, so every miner's emission fell "
             "together. This is the subnet, not this miner."),
            "Nothing to fix on your side; watch the subnet's announcements and the next "
            "snapshots.",
            [Evidence("own emission change %", snap.block, round(own_change, 1)),
             Evidence("total miner emission (rao)", snap.block, 0, total0, "before")],
        ))
    elif dropped and subnet_change is not None and subnet_change <= t["total_drop_pct"]:
        held = share_ratio is not None and share_ratio >= t["share_held_ratio"]
        ev = [Evidence("own emission change %", snap.block, round(own_change, 1)),
              Evidence("subnet total miner emission change %", snap.block,
                       round(subnet_change, 1)),
              Evidence("share of miner emission", snap.block, round(share_now or 0, 6),
                       round(share0, 6))]
        own0 = subnet_info["owner_share_before"]
        if pool.owner_share is not None and own0 is not None and pool.owner_share - own0 >= 0.05:
            ev.append(Evidence("share of incentive sent to the owner's UIDs (burned or "
                               "recycled)", snap.block, round(pool.owner_share, 3),
                               round(own0, 3)))
        if held:
            causes.append(Cause(
                "SUBNET_WIDE_DROP",
                "The whole subnet dropped, not just you",
                "The subnet's total miner emission fell and your share of it held.",
                "Nothing to fix on your side; watch the subnet's announcements.",
                ev,
            ))
        else:
            causes.append(Cause(
                "SUBNET_DROP_AND_SHARE_FELL",
                "The subnet dropped, and your share fell too",
                "The subnet's total miner emission fell, and your share of it fell as well, "
                "so more than one cause may be at work.",
                "Check the other findings for your own part of the drop.",
                ev,
            ))

    # Emission concentrating on a few miners: context, not a proven cause.
    top0, hhi0 = subnet_info["top10_share_before"], subnet_info["hhi_norm_before"]
    if (dropped and pool.top10 is not None and top0 is not None and hhi0 is not None
            and pool.hhi_norm is not None
            and pool.top10 - top0 >= t["concentration_top10_rise"]
            and pool.hhi_norm >= t["concentration_hhi_min"]
            and pool.hhi_norm >= t["concentration_hhi_ratio"] * max(hhi0, 1e-9)):
        context.append(Cause(
            "EMISSION_CONCENTRATED",
            "Miner emission moved to fewer miners",
            "The top 10 miners' share of miner emission and its concentration (HHI) rose "
            "sharply in the same window. This happened alongside the drop; it does not by "
            "itself show why.",
            "Compare your output with the miners that gained, and read the subnet's "
            "announcements for a scoring change.",
            [Evidence("top-10 share of miner emission", snap.block, round(pool.top10, 3),
                      round(top0, 3)),
             Evidence("concentration (normalised HHI)", snap.block, round(pool.hhi_norm, 4),
                      round(hhi0, 4)),
             Evidence("miners earning incentive", snap.block, pool.paid,
                      subnet_info["paid_miners_before"])],
        ))
    subnet_wide = {c.code for c in causes} & {"SUBNET_WIDE_DROP"}

    if role == "miner":
        # 2. Validators stopped weighting this miner: fewer validators, not just a
        # smaller share (a smaller share alone is competition or a subnet shift).
        base_count = (
            statistics.median((r.w_in_count or 0) for r in own_base) if own_base else 0
        )
        if "NO_VALIDATOR_WEIGHTS" in findings or (
            n.w_in_count is not None and base_count > 0 and n.w_in_count < 0.5 * base_count
        ):
            ev = [Evidence("validators setting weight on you", snap.block, n.w_in_count)]
            if own_base:
                ev.append(Evidence("validators weighting you before (median)",
                                   base_snaps[-1].block, base_count))
            if n.incentive == 0 or (own_change is not None and own_change < -50):
                ev.append(Evidence("incentive now", snap.block, round(n.incentive, 6)))
            if n.axon is None:
                ev.append(Evidence("axon published on chain", snap.block, None))
            hours_registered = (snap.block - n.block_at_registration) * BLOCK_SECONDS / 3600
            new = not own_base and hours_registered < 24
            never = new or (bool(own_base) and base_count == 0)
            title = (
                "No validator has scored this miner since it registered" if new
                else "No validator scores this miner" if never
                else "Validators stopped scoring this miner"
            )
            explanation = (
                f"It registered about {hours_registered:.0f} h ago and no validator sets "
                "weight on it yet. " if new else
                "No validator sets weight on you now, and none did before either, "
                "so you earn nothing. " if never else
                "Fewer validators set weight on you than before, so your incentive falls. "
            ) + GENERIC_NOT_WEIGHTING
            causes.append(Cause(
                "VALIDATORS_NOT_WEIGHTING",
                title,
                subnet_explanation(snap.netuid, "VALIDATORS_NOT_WEIGHTING", explanation,
                                   GENERIC_NOT_WEIGHTING),
                advice(snap.netuid, "VALIDATORS_NOT_WEIGHTING",
                       "Test the axon port from another machine, read the miner log for "
                       "rejected or timed-out requests, and compare your version with the "
                       "subnet's latest."),
                ev,
            ))
        # 3. Axon not published.
        if "AXON_NOT_SERVED" in findings:
            causes.append(Cause(
                "AXON_NOT_SERVED",
                "The miner is not published on chain",
                subnet_explanation(snap.netuid, "AXON_NOT_SERVED", "No IP and port are "
                                   "registered for this hotkey, so validators cannot query it."),
                advice(snap.netuid, "AXON_NOT_SERVED", "Start the miner with the correct "
                       "external IP and port so it serves its axon."),
                [Evidence("axon", snap.block, None)],
            ))
        # 4. Out-competed: as many validators weight it, but its share of their
        # weight fell. (A count says nothing about *which* validators; the
        # wording claims only what the data shows.)
        if own_base and own_change is not None and own_change < -30 and not subnet_wide:
            base_count = statistics.median((r.w_in_count or 0) for r in own_base)
            shares = [r.w_in_share for r in own_base if r.w_in_share is not None]
            base_share = statistics.median(shares) if shares else None
            share_fell = (
                base_share is not None and n.w_in_share is not None
                and n.w_in_share < 0.8 * base_share
            )
            if (
                n.w_in_count is not None and base_count > 0
                and n.w_in_count >= base_count and share_fell
            ):
                causes.append(Cause(
                    "OUTPERFORMED",
                    "Other miners are scoring higher",
                    "As many validators weight you as before, but your share of their "
                    "weight fell.",
                    "Compare your output with the top miners and the subnet's scoring code.",
                    [Evidence("own emission change %", snap.block, round(own_change, 1)),
                     Evidence("validators weighting you", snap.block, n.w_in_count, base_count),
                     Evidence("share of incoming weight", snap.block,
                              round(n.w_in_share, 6), round(base_share, 6))],
                ))
    else:
        if "WEIGHTS_INACTIVE" in findings or "WEIGHTS_STALE" in findings:
            f = findings.get("WEIGHTS_INACTIVE") or findings["WEIGHTS_STALE"]
            ev = [Evidence("blocks since last weights", snap.block, f.evidence["blocks_since"],
                           f.evidence.get("activity_cutoff") or f.evidence.get("threshold"),
                           "limit")]
            if own_change is not None and own_change < -20:
                ev.append(Evidence("own emission change %", snap.block, round(own_change, 1)))
            if n.vtrust is not None and own_base and own_base[-1].vtrust is not None \
                    and n.vtrust < own_base[-1].vtrust - 0.1:
                ev.append(Evidence("vtrust", snap.block, round(n.vtrust, 3),
                                   round(own_base[-1].vtrust, 3)))
            causes.append(Cause(
                "VALIDATOR_NOT_SETTING_WEIGHTS",
                "The validator stopped setting weights",
                "Weights are getting old; dividends fall and the chain will mark the "
                "validator inactive at the activity cutoff.",
                "Check that the validator loop runs and its set_weights calls succeed.",
                ev,
            ))
        elif "LOW_VTRUST" in findings:
            f = findings["LOW_VTRUST"]
            causes.append(Cause(
                "WEIGHTS_OFF_CONSENSUS",
                "Your weights disagree with the other validators",
                "VTrust measures how well your weights match consensus.",
                "Run the subnet's current validator release and check your scoring inputs.",
                [Evidence("vtrust", snap.block, f.evidence["vtrust"],
                          f.evidence["validator_median"], "validator median")],
            ))
        if "NO_VALIDATOR_PERMIT" in findings:
            permitted = [v.total_stake_rao for v in snap.neurons if v.validator_permit]
            causes.append(Cause(
                "NO_PERMIT",
                "Stake is below the validator permit threshold",
                "Only the top-staked neurons get a permit; without one your weights do not count.",
                "Add stake (or attract delegation) above the lowest permitted validator.",
                [Evidence("your stake (rao)", snap.block, n.total_stake_rao,
                          min(permitted) if permitted else None, "lowest stake with a permit")],
            ))

    # 5. Re-registered: same hotkey, new registration (it was evicted and came back).
    if earlier_life:
        causes.append(Cause(
            "REREGISTERED",
            "This hotkey was deregistered and registered again",
            "Its registration changed, so history before it belongs to an earlier life.",
            "Fix what got it evicted before immunity ends again.",
            [Evidence("registration block", snap.block, n.block_at_registration,
                      earlier_life[0].block_at_registration),
             Evidence("uid", snap.block, n.uid, earlier_life[0].uid)],
        ))

    # The subnet's own rules changed in the window: the line can move with no change here.
    from .params import changes as rule_changes

    recent = [s for s in history if s.block >= snap.block - _blocks(CHANGE_WINDOW_HOURS * 2)]
    ruled = rule_changes(recent + [snap])
    if ruled:
        causes.append(Cause(
            "SUBNET_RULES_CHANGED",
            "The subnet's rules changed recently",
            "A setting that bears on registration, eviction or scoring changed, so the "
            "eviction line and earnings can move without any change on this neuron's side.",
            "; ".join(f"{c.name}: {c.before} to {c.after}" + (f" ({c.impact})" if c.impact else "")
                      for c in ruled[-3:]) + ".",
            [Evidence(c.name, c.block, c.after, c.before, "before") for c in ruled[-3:]],
        ))

    # 6. Immunity just ended and emission is at the bottom.
    if "EVICTION_RISK" in findings:
        f = findings["EVICTION_RISK"]
        at_immunity_end = "rank_when_immunity_ends" in f.evidence
        if at_immunity_end:
            ev = [Evidence("eviction rank when immunity ends", snap.block,
                           f.evidence["rank_when_immunity_ends"], f.evidence.get("threshold_rank"),
                           "warning threshold"),
                  Evidence("blocks of immunity left", snap.block,
                           f.evidence.get("immunity_blocks_left"))]
        else:
            ev = [Evidence("eviction rank", snap.block, f.evidence.get("rank"),
                           f.evidence.get("threshold_rank"), "warning threshold")]
        if not at_immunity_end and (
            snap.block - n.block_at_registration - snap.immunity_period < _blocks(48)
        ):
            ev.append(Evidence("blocks since immunity ended", snap.block,
                               snap.block - n.block_at_registration - snap.immunity_period))
        if f.evidence.get("eta_hours") is not None:
            ev.append(Evidence("estimated hours to eviction", snap.block, f.evidence["eta_hours"],
                               f.evidence.get("threshold_hours"), "warning threshold"))
        causes.append(Cause(
            "LOWEST_EMISSION_NOT_IMMUNE",
            "Lowest emission among neurons that can be evicted"
            if not at_immunity_end else "Lowest emission when its immunity ends",
            "On a full subnet each new registration evicts the non-immune neuron with the "
            "lowest emission." + (" Its immunity is about to run out, and it would then be "
                                  "near the front of the line." if at_immunity_end else ""),
            "Raise emission quickly or expect deregistration; re-registering costs a burn.",
            ev,
        ))

    order = {"high": 0, "medium": 1, "low": 2}
    causes.sort(key=lambda c: order[c.confidence])
    return Diagnosis(snap.netuid, hotkey, snap.block, role, report, own_change, subnet_change,
                     causes, change_hours, context, subnet_info)
