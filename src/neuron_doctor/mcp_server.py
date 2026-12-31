"""Read-only MCP server over Neuron Doctor's recorded data.

Every tool answers from the collector's database through ``service``, the same
engine the CLI and the web API use. It never touches a wallet, never signs or
sends anything, and never calls the chain itself.

Run: ``neuron-doctor mcp --db data/neuron-doctor.sqlite`` (stdio transport), or
``neuron-doctor mcp --api https://neurondoctor.mmcpro22.xyz`` to answer from a
Neuron Doctor site instead; with no database on the machine the public site is
used. The site mode makes read-only HTTPS requests and nothing else.
"""

from __future__ import annotations

import os
from typing import Any

from . import service
from .store import Store

INSTRUCTIONS = (
    "Neuron Doctor diagnoses Bittensor miners and validators from recorded public chain "
    "data. Use find_hotkey first when the subnet is unknown. Every answer carries the block "
    "and the age of the data it is based on; say so when the data is old. Causes come with "
    "evidence and a confidence: report them as likely causes, not certainties. The tools are "
    "read-only."
)


class _Local:
    """The collector's database on this machine."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    def _run(self, fn, *args) -> Any:
        with Store(self.db_path, read_only=True) as store:
            return fn(store, *args)

    def subnets(self):
        return self._run(service.subnets)

    def find_hotkey(self, hotkey):
        return self._run(service.find_hotkey, hotkey)

    def diagnosis(self, netuid, hotkey):
        return self._run(service.diagnosis, netuid, hotkey)

    def eviction_line(self, netuid, top):
        return self._run(service.eviction_line, netuid, top)

    def survival(self, netuid, hotkey, change):
        return self._run(service.survival, netuid, hotkey, (change,) if change else ())

    def validator_xray(self, netuid, hotkey, window_hours):
        return self._run(service.validator_xray, netuid, hotkey, window_hours)

    def timeline(self, netuid, hotkey, days):
        return self._run(service.timeline, netuid, hotkey, days)

    def ondemand(self, netuid, hotkey):
        from .chain import BittensorSource
        from .ondemand import OnDemand

        if not hasattr(self, "_od"):
            def recorded() -> set[int]:
                with Store(self.db_path, read_only=True) as s:
                    return set(s.netuids())
            self._od = OnDemand(BittensorSource, recorded=recorded)
        return self._od.diagnose(netuid, hotkey)


class _Site:
    """A Neuron Doctor web API, such as the public site. Its X-Ray window is a day
    and its timeline a week, whatever the tool call asks."""

    def __init__(self, remote) -> None:
        self.r = remote

    def subnets(self):
        return self.r.subnets()

    def find_hotkey(self, hotkey):
        return self.r.find_hotkey(hotkey)

    def diagnosis(self, netuid, hotkey):
        return self.r.diagnosis(netuid, hotkey)

    def eviction_line(self, netuid, top):
        return self.r.eviction_line(netuid, top)

    def survival(self, netuid, hotkey, change):
        return self.r.survival(netuid, hotkey, change)

    def validator_xray(self, netuid, hotkey, window_hours):
        return self.r.validator_xray(netuid, hotkey)

    def timeline(self, netuid, hotkey, days):
        return self.r.timeline(netuid, hotkey)

    def ondemand(self, netuid, hotkey):
        return self.r.ondemand(netuid, hotkey)


def build_server(db_path: str | None = None, api: str | None = None):
    """An MCP server answering from ``db_path``, or from the web API at ``api``."""
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    if api:
        from .remote import Remote
        backend: Any = _Site(Remote(api))
        source = f" Answers come from the Neuron Doctor site at {api}."
    else:
        backend = _Local(db_path or "data/neuron-doctor.sqlite")
        source = ""
    server = MCPServer("neuron-doctor", instructions=INSTRUCTIONS + source)
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                open_world_hint=bool(api))

    @server.tool(annotations=read_only)
    def list_subnets() -> list[dict]:
        """Subnets with recorded data, with the latest block and how old it is."""
        return backend.subnets()

    @server.tool(annotations=read_only)
    def find_hotkey(hotkey: str) -> list[dict]:
        """Recorded subnets where a hotkey (SS58 address) is registered now, with its uid."""
        return backend.find_hotkey(hotkey)

    @server.tool(annotations=read_only)
    def check_neuron(netuid: int, hotkey: str) -> dict:
        """Health score, findings with evidence, eviction risk and likely root causes."""
        return backend.diagnosis(netuid, hotkey)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                             open_world_hint=True))
    def diagnose_any_subnet(netuid: int, hotkey: str | None = None) -> dict:
        """On-demand diagnosis of a subnet that is not recorded: one live snapshot with
        the eviction line and the hotkey's place in it. No history, so no time until
        eviction, causes, alerts or accuracy figures. Recorded subnets answer with mode
        "Continuous monitoring": use check_neuron for those."""
        return backend.ondemand(netuid, hotkey)

    @server.tool(annotations=read_only)
    def get_eviction_line(netuid: int, top: int = 10) -> dict:
        """The neurons next in line to be evicted, and those whose immunity ends within a day."""
        return backend.eviction_line(netuid, min(max(top, 1), 50))

    @server.tool(annotations=read_only)
    def simulate_survival(netuid: int, hotkey: str, emission_change_pct: float = 0.0) -> dict:
        """Place in line and time left if this neuron's emission or the registration rate
        changed, and the emission needed to be outside the first 5, 10 and 20 in line."""
        return backend.survival(netuid, hotkey, emission_change_pct)

    @server.tool(annotations=read_only)
    def validator_xray(netuid: int, hotkey: str, window_hours: float = 24.0) -> dict:
        """Which validators weight this miner now versus earlier, which stopped or
        reduced, and the support it lost (weights show what changed, not why)."""
        return backend.validator_xray(netuid, hotkey, window_hours)

    @server.tool(annotations=read_only)
    def get_incident_timeline(netuid: int, hotkey: str, days: float = 7.0) -> dict:
        """What changed for this hotkey, in order: registration, immunity, drops, eviction."""
        return backend.timeline(netuid, hotkey, min(days, 30.0))

    return server


def main(db_path: str | None = None, api: str | None = None) -> None:  # pragma: no cover
    path = db_path or os.environ.get("NEURON_DOCTOR_DB", "data/neuron-doctor.sqlite")
    build_server(path, api).run("stdio")
