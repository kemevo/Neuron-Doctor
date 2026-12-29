"""Turning health findings into alerts without crying wolf.

Brakes against false alarms (all on by default):

- **Confirmation:** a finding must appear in ``confirm`` consecutive
  evaluations before an alert opens. Two kinds open at once: a registration
  miss (a fact) and a critical eviction risk (the eviction may come before a
  second reading).
- **Hysteresis:** an open alert closes only after the finding has been absent
  for ``clear`` consecutive evaluations.
- **Subnet-wide suppression:** when most miners on the subnet lose incentive
  or validator weights at the same time, the problem is the subnet, not you;
  per-miner alerts for those codes are held back and one subnet notice is
  raised instead.
- **One alert per incident:** while an alert is open only a severity change
  produces another message.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from .health import CRITICAL, INFO, Finding, HealthReport
from .models import BLOCK_SECONDS, SubnetSnapshot

SUBNET_WIDE_CODES = {"ZERO_INCENTIVE", "LOW_INCENTIVE", "NO_VALIDATOR_WEIGHTS"}
SUBNET_WIDE_FRACTION = 0.5
# A subnet-wide problem ends only once its share falls below this, on
# ``clear`` readings in a row, so a subnet sitting near the line does not flap.
SUBNET_WIDE_CLEAR_FRACTION = 0.4
IMMEDIATE_CODES = {"NOT_REGISTERED"}
# What it means when a finding goes away, when "resolved" would mislead.
CLOSE_TITLES = {
    "IMMUNITY_ENDING": "Immunity has ended: the eviction rule now applies to this neuron",
    "NOT_REGISTERED": "Registered on the subnet again",
}


def _immunity_close(report: HealthReport) -> tuple[str, str]:
    """Title and severity when the immunity warning closes. Immunity running out is
    not good news (the neuron can now be evicted), so it is a warning with its
    place in line; immunity that no longer ends within a day is good news."""
    m = report.metrics or {}
    left = m.get("immunity_blocks_left") or 0
    if left > 0:
        return (f"Immunity no longer ends within a day ({left} blocks left)", "info")
    rank, cands, eta = m.get("eviction_rank"), m.get("eviction_candidates"), m.get(
        "eviction_eta_hours")
    where = ""
    if rank:
        where = f" (number {rank}" + (f" of {cands}" if cands else "") + " in line"
        where += f", about {eta:.1f} h at the recent registration rate)" if eta else ")"
    return CLOSE_TITLES["IMMUNITY_ENDING"] + where, "warn"


def _eviction_close(report: HealthReport, last: Finding) -> str:
    """Title when the eviction warning closes.

    A neuron still in its immunity period is not "now immune": it was immune all
    along and its warning was about where it lands once immunity ends. Say that
    place and the time left. Immunity that grew since the last warning means the
    hotkey registered again.
    """
    m = report.metrics or {}
    rank = m.get("eviction_rank")
    if rank:
        return f"No longer close to eviction (now number {rank} in line)"
    left = m.get("immunity_blocks_left") or 0
    if left <= 0:
        return "No longer close to eviction (not in the eviction line)"
    seconds = left * BLOCK_SECONDS
    when = (f"about {seconds / 3600:.1f} h" if seconds >= 3600
            else f"about {max(1, round(seconds / 60))} min")
    before = (last.evidence or {}).get("immunity_blocks_left")
    if before is None or left > before:
        return f"No longer close to eviction (registered again, immune for {when})"
    end, cands = m.get("rank_when_immunity_ends"), m.get("candidates_when_immunity_ends")
    if end:
        where = f"it would be number {end}" + (f" of {cands}" if cands else "") + " in line"
    else:
        where = "it would not be in the eviction line"
    return (f"No longer close to eviction when its immunity ends in {when} "
            f"({where})")


@dataclass
class Alert:
    kind: str  # open | escalate | close | subnet_wide | preliminary
    netuid: int
    hotkey: str
    code: str
    severity: str
    block: int
    at: float
    title: str = ""
    evidence: dict = field(default_factory=dict)
    suggestion: str = ""


@dataclass
class _State:
    pending: dict[str, int] = field(default_factory=dict)
    absent: dict[str, int] = field(default_factory=dict)
    open: dict[str, Finding] = field(default_factory=dict)


def subnet_wide_fractions(snap: SubnetSnapshot) -> dict[str, float]:
    """Share of the subnet's miners hit by each code that can be subnet-wide."""
    miners = [n for n in snap.neurons if not n.validator_permit]
    if not miners:
        return {}
    zero = sum(1 for n in miners if n.incentive == 0) / len(miners)
    out = {"ZERO_INCENTIVE": zero, "LOW_INCENTIVE": zero}
    known = [n for n in miners if n.w_in_count is not None]
    if known:
        out["NO_VALIDATOR_WEIGHTS"] = sum(1 for n in known if n.w_in_count == 0) / len(known)
    return out


def subnet_wide_problems(snap: SubnetSnapshot) -> set[str]:
    """Codes that currently hit most miners of the subnet at once."""
    return {c for c, f in subnet_wide_fractions(snap).items() if f >= SUBNET_WIDE_FRACTION}


class AlertEngine:
    def __init__(self, confirm: int = 2, clear: int = 2, urgent_eviction: bool = True,
                 preliminary: bool = False):
        self.confirm = max(1, confirm)
        # Also emit a "preliminary" alert on the first risky eviction reading,
        # before ``confirm`` readings open the warning. Opening is unchanged.
        self.preliminary = preliminary
        self.clear = max(1, clear)
        self.urgent_eviction = urgent_eviction
        self._state: dict[tuple[int, str], _State] = {}
        self._subnet_active: dict[int, set[str]] = {}
        self._subnet_low: dict[tuple[int, str], int] = {}
        self._noticed: set[int] = set()

    def open_alerts(self, netuid: int, hotkey: str) -> dict[str, Finding]:
        return dict(self._state.get((netuid, hotkey), _State()).open)

    def subnet_problems(self, netuid: int) -> set[str]:
        """Codes currently held back on this subnet as subnet-wide."""
        return set(self._subnet_active.get(netuid, set()))

    def subnet_notice(self, snap: SubnetSnapshot, at: float) -> list[Alert]:
        """One notice when the subnet as a whole degrades, one when it has recovered.

        A code becomes subnet-wide at ``SUBNET_WIDE_FRACTION`` of miners and stays so
        until its share is below ``SUBNET_WIDE_CLEAR_FRACTION`` for ``clear``
        readings. A notice goes out only when a new code joins; codes leaving
        one by one send nothing until the whole problem has cleared.
        """
        fractions = subnet_wide_fractions(snap)
        active = self._subnet_active.setdefault(snap.netuid, set())
        new = {c for c, f in fractions.items() if f >= SUBNET_WIDE_FRACTION} - active
        for code in list(active):
            key = (snap.netuid, code)
            if fractions.get(code, 0.0) < SUBNET_WIDE_CLEAR_FRACTION:
                self._subnet_low[key] = self._subnet_low.get(key, 0) + 1
                if self._subnet_low[key] >= self.clear:
                    active.discard(code)
                    self._subnet_low.pop(key)
            else:
                self._subnet_low.pop(key, None)
        active |= new
        if new:
            self._noticed.add(snap.netuid)
            codes = sorted(active)
            return [Alert("subnet_wide", snap.netuid, "", ",".join(codes), "warn",
                          snap.block, at, "Most miners on this subnet are affected at once",
                          {"codes": codes,
                           "share_of_miners": {c: round(fractions[c], 2) for c in sorted(new)}},
                          "Likely a subnet-side issue (validator outage, new release). "
                          "Personal alerts for these codes are held back.")]
        if not active and snap.netuid in self._noticed:
            self._noticed.discard(snap.netuid)
            return [Alert("close", snap.netuid, "", "SUBNET_WIDE", "info", snap.block, at,
                          "Subnet-wide problem cleared")]
        return []

    def evaluate(
        self, report: HealthReport, at: float, suppressed: Iterable[str] = ()
    ) -> list[Alert]:
        key = (report.netuid, report.hotkey)
        st = self._state.setdefault(key, _State())
        suppressed = set(suppressed)
        # Info findings are notes for the web page and the API, never alerts.
        present = {f.code: f for f in report.findings
                   if f.code not in suppressed and f.severity != INFO}
        out: list[Alert] = []

        for code, finding in present.items():
            st.absent.pop(code, None)
            if code in st.open:
                prev = st.open[code]
                if finding.severity == CRITICAL and prev.severity != CRITICAL:
                    out.append(self._alert("escalate", report, finding, at))
                st.open[code] = finding
                continue
            st.pending[code] = st.pending.get(code, 0) + 1
            urgent = (
                self.urgent_eviction and code == "EVICTION_RISK" and finding.severity == CRITICAL
            )
            needed = 1 if code in IMMEDIATE_CODES or urgent else self.confirm
            if st.pending[code] >= needed:
                st.pending.pop(code)
                st.open[code] = finding
                out.append(self._alert("open", report, finding, at))
            elif self.preliminary and code == "EVICTION_RISK" and st.pending[code] == 1:
                out.append(self._alert("preliminary", report, finding, at))

        for code in list(st.pending):
            if code not in present:
                st.pending.pop(code)
        if "NOT_REGISTERED" in present:
            # The hotkey is gone: its other findings no longer apply, but they
            # were not resolved either. Drop them without a "resolved" message.
            for code in [c for c in st.open if c != "NOT_REGISTERED"]:
                st.open.pop(code)
                st.absent.pop(code, None)
        for code in list(st.open):
            if code in present:
                continue
            st.absent[code] = st.absent.get(code, 0) + 1
            if st.absent[code] >= self.clear or code == "NOT_REGISTERED":
                finding = st.open.pop(code)
                st.absent.pop(code)
                title = CLOSE_TITLES.get(code, f"Resolved: {finding.title}")
                severity = "info"
                if code == "EVICTION_RISK":
                    title = _eviction_close(report, finding)
                elif code == "IMMUNITY_ENDING":
                    title, severity = _immunity_close(report)
                out.append(Alert("close", report.netuid, report.hotkey, code, severity,
                                 report.block, at, title))
        return out

    @staticmethod
    def _alert(kind: str, report: HealthReport, f: Finding, at: float) -> Alert:
        return Alert(kind, report.netuid, report.hotkey, f.code, f.severity, report.block, at,
                     f.title, dict(f.evidence), f.suggestion)
