import asyncio
import json
import time
from urllib.parse import urlparse

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from typer.testing import CliRunner  # noqa: E402

from neuron_doctor.cli import app as cli  # noqa: E402
from neuron_doctor.fake import SimulatedSubnet  # noqa: E402
from neuron_doctor.remote import Remote, RemoteError  # noqa: E402
from neuron_doctor.risk import eviction_order  # noqa: E402
from neuron_doctor.store import Store  # noqa: E402
from neuron_doctor.web.api import create_app  # noqa: E402


@pytest.fixture
def site(tmp_path, monkeypatch):
    """A Neuron Doctor web app that Remote reaches through the test client."""
    sim = SimulatedSubnet(seed=9, registrations_every=300)
    sim.start_time = time.time() - 39 * 100 * 12
    path = tmp_path / "db.sqlite"
    with Store(path) as store:
        for _ in range(40):
            store.save(sim.snapshot())
            sim.advance(100)
        snap = store.latest(sim.netuid)
    c = TestClient(create_app(str(path), per_minute=1000))
    calls = []

    def get(self, p, **params):
        q = {k: v for k, v in params.items() if v is not None}
        calls.append((self.base, p, q))
        r = c.get(p, params=q)
        if r.status_code >= 400:
            raise RemoteError(f"{self.base} answered {r.status_code}: {r.json().get('detail')}")
        return r.json()

    monkeypatch.setattr(Remote, "get", get)
    return sim, snap, calls


def test_remote_only_takes_web_addresses():
    with pytest.raises(ValueError):
        Remote("file:///etc/passwd")
    assert Remote("https://example.org/").base == "https://example.org"


def test_ask_needs_no_local_data(site, tmp_path, monkeypatch):
    sim, snap, calls = site
    monkeypatch.chdir(tmp_path)  # no data/ folder here
    hk = eviction_order(snap)[0].hotkey
    r = CliRunner().invoke(cli, ["ask", hk, "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.output)
    assert out[0]["netuid"] == sim.netuid and out[0]["hotkey"] == hk
    assert urlparse(calls[0][0]).hostname == "neurondoctor.mmcpro22.xyz"
    r = CliRunner().invoke(cli, ["ask", hk, "--netuid", str(sim.netuid)])
    assert r.exit_code == 0 and "eviction risk" in r.output


def test_ask_says_when_a_hotkey_is_not_recorded(site):
    r = CliRunner().invoke(cli, ["ask", "5" + "A" * 47])
    assert r.exit_code != 0


def test_mcp_answers_from_a_site(site):
    from neuron_doctor.mcp_server import build_server

    sim, snap, calls = site
    hk = eviction_order(snap)[0].hotkey
    server = build_server(api="https://example.org")

    async def go():
        tools = await server.list_tools()
        assert all(t.annotations.read_only_hint for t in tools)
        return await server.call_tool("check_neuron", {"netuid": sim.netuid, "hotkey": hk})

    asyncio.run(go())
    assert calls[-1][1] == f"/api/diagnosis/{sim.netuid}/{hk}"
    assert calls[-1][0] == "https://example.org"
