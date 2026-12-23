import asyncio
import json

from neuron_doctor import service
from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.risk import eviction_order
from neuron_doctor.store import Store


def _db(tmp_path):
    sim = SimulatedSubnet(seed=9, registrations_every=300)
    path = tmp_path / "db.sqlite"
    with Store(path) as store:
        for _ in range(50):
            store.save(sim.snapshot())
            sim.advance(100)
        snap = store.latest(sim.netuid)
    return path, sim, snap


def test_service_answers_are_json_and_carry_the_block(tmp_path):
    path, sim, snap = _db(tmp_path)
    hk = eviction_order(snap)[0].hotkey
    with Store(path) as store:
        d = service.diagnosis(store, sim.netuid, hk)
        assert d["data"]["block"] == snap.block and d["registered"]
        assert any(f["code"] == "EVICTION_RISK" for f in d["findings"])
        assert service.find_hotkey(store, hk) == [
            {"netuid": sim.netuid, "uid": snap.by_hotkey(hk).uid, "role": "miner"}]
        line = service.eviction_line(store, sim.netuid, 3)
        assert line["line"][0]["hotkey"] == hk
        for out in (d, line, service.survival(store, sim.netuid, hk),
                    service.validator_xray(store, sim.netuid, hk),
                    service.timeline(store, sim.netuid, hk), service.subnets(store)):
            json.dumps(out)


def test_mcp_server_lists_read_only_tools_and_answers(tmp_path):
    from neuron_doctor.mcp_server import build_server

    path, sim, snap = _db(tmp_path)
    server = build_server(str(path))

    async def go():
        tools = await server.list_tools()
        names = {t.name for t in tools}
        assert {"check_neuron", "find_hotkey", "validator_xray", "simulate_survival",
                "get_eviction_line", "get_incident_timeline", "list_subnets"} <= names
        assert all(t.annotations.read_only_hint for t in tools)
        return await server.call_tool("list_subnets", {})

    result = asyncio.run(go())
    assert str(sim.netuid) in json.dumps(result, default=str)
