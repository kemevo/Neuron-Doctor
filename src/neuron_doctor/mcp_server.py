"""Read-only MCP server over Neuron Doctor's recorded data.

Every tool answers from the collector's database through ``service``, the same
engine the CLI and the web API use. It never touches a wallet, never signs or
sends anything, and never calls the chain itself.

Run: ``neuron-doctor mcp --db data/neuron-doctor.sqlite`` (stdio transport).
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


def build_server(db_path: str):
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    server = MCPServer("neuron-doctor", instructions=INSTRUCTIONS)
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)

    def with_store(fn, *args, **kwargs) -> Any:
        with Store(db_path, read_only=True) as store:
            return fn(store, *args, **kwargs)

    @server.tool(annotations=read_only)
    def list_subnets() -> list[dict]:
        """Subnets with recorded data, with the latest block and how old it is."""
        return with_store(service.subnets)

    @server.tool(annotations=read_only)
    def find_hotkey(hotkey: str) -> list[dict]:
        """Recorded subnets where a hotkey (SS58 address) is registered now, with its uid."""
        return with_store(service.find_hotkey, hotkey)

    @server.tool(annotations=read_only)
    def check_neuron(netuid: int, hotkey: str) -> dict:
        """Health score, findings with evidence, eviction risk and likely root causes."""
        return with_store(service.diagnosis, netuid, hotkey)

    @server.tool(annotations=read_only)
    def get_eviction_line(netuid: int, top: int = 10) -> dict:
        """The neurons next in line to be evicted, and those whose immunity ends within a day."""
        return with_store(service.eviction_line, netuid, min(max(top, 1), 50))

    @server.tool(annotations=read_only)
    def simulate_survival(netuid: int, hotkey: str, emission_change_pct: float = 0.0) -> dict:
        """Place in line and time left if this neuron's emission or the registration rate
        changed, and the emission needed to be outside the first 5, 10 and 20 in line."""
        extra = (emission_change_pct,) if emission_change_pct else ()
        return with_store(service.survival, netuid, hotkey, extra)

    @server.tool(annotations=read_only)
    def validator_xray(netuid: int, hotkey: str, window_hours: float = 24.0) -> dict:
        """Which validators weight this miner now versus earlier, and which stopped and why."""
        return with_store(service.validator_xray, netuid, hotkey, window_hours)

    @server.tool(annotations=read_only)
    def get_incident_timeline(netuid: int, hotkey: str, days: float = 7.0) -> dict:
        """What changed for this hotkey, in order: registration, immunity, drops, eviction."""
        return with_store(service.timeline, netuid, hotkey, min(days, 30.0))

    return server


def main(db_path: str | None = None) -> None:  # pragma: no cover - stdio loop
    path = db_path or os.environ.get("NEURON_DOCTOR_DB", "data/neuron-doctor.sqlite")
    build_server(path).run("stdio")
