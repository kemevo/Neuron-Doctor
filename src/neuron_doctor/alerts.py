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

from .health import CRITICAL, Finding, HealthReport
from .models import SubnetSnapshot

SUBNET_WIDE_CODES = {"ZERO_INCENTIVE", "LOW_INCENTIVE", "NO_VALIDATOR_WEIGHTS"}
SUBNET_WIDE_FRACTION = 0.5
IMMEDIATE_CODES = {"NOT_REGISTERED"}
# What it means when a finding goes away, when "resolved" would mislead.
CLOSE_TITLES = {
    "IMMUNITY_ENDING": "Immunity has ended: the eviction rule now applies to this neuron",
    "NOT_REGISTERED": "Registered on the subnet again",
}


@dataclass
class Alert:
    kind: str  # open | escalate | close | subnet_wide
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


def subnet_wide_problems(snap: SubnetSnapshot) -> set[str]:
    """Codes that currently hit most miners of the subnet at once."""
    miners = [n for n in snap.neurons if not n.validator_permit]
    if not miners:
        return set()
    out = set()
    zero_inc = sum(1 for n in miners if n.incentive == 0)
    if zero_inc / len(miners) >= SUBNET_WIDE_FRACTION:
        out |= {"ZERO_INCENTIVE", "LOW_INCENTIVE"}
    known = [n for n in miners if n.w_in_count is not None]
    if known and sum(1 for n in known if n.w_in_count == 0) / len(known) >= SUBNET_WIDE_FRACTION:
        out.add("NO_VALIDATOR_WEIGHTS")
    return out


class AlertEngine:
    def __init__(self, confirm: int = 2, clear: int = 2, urgent_eviction: bool = True):
        self.confirm = max(1, confirm)
        self.clear = max(1, clear)
        self.urgent_eviction = urgent_eviction
        self._state: dict[tuple[int, str], _State] = {}
        self._subnet_notice: dict[int, frozenset[str]] = {}

    def open_alerts(self, netuid: int, hotkey: str) -> dict[str, Finding]:
        return dict(self._state.get((netuid, hotkey), _State()).open)

    def subnet_notice(self, snap: SubnetSnapshot, at: float) -> list[Alert]:
        """One notice when the subnet as a whole degrades (and when it recovers)."""
        problems = frozenset(subnet_wide_problems(snap))
        before = self._subnet_notice.get(snap.netuid, frozenset())
        self._subnet_notice[snap.netuid] = problems
        if problems == before:
            return []
        if problems:
            return [Alert("subnet_wide", snap.netuid, "", ",".join(sorted(problems)), "warn",
                          snap.block, at, "Most miners on this subnet are affected at once",
                          {"codes": sorted(problems)},
                          "Likely a subnet-side issue (validator outage, new release). "
                          "Personal alerts for these codes are held back.")]
        return [Alert("close", snap.netuid, "", "SUBNET_WIDE", "info", snap.block, at,
                      "Subnet-wide problem cleared")]

    def evaluate(
        self, report: HealthReport, at: float, suppressed: Iterable[str] = ()
    ) -> list[Alert]:
        key = (report.netuid, report.hotkey)
        st = self._state.setdefault(key, _State())
        suppressed = set(suppressed)
        present = {f.code: f for f in report.findings if f.code not in suppressed}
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
                if code == "EVICTION_RISK":
                    rank = report.metrics.get("eviction_rank")
                    now = f"now number {rank} in line" if rank else "now immune"
                    title = f"No longer close to eviction ({now})"
                out.append(Alert("close", report.netuid, report.hotkey, code, "info",
                                 report.block, at, title))
        return out

    @staticmethod
    def _alert(kind: str, report: HealthReport, f: Finding, at: float) -> Alert:
        return Alert(kind, report.netuid, report.hotkey, f.code, f.severity, report.block, at,
                     f.title, dict(f.evidence), f.suggestion)
