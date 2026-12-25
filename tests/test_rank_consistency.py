"""Every surface reports the same place in line for the same snapshot.

The home page, diagnosis, line, simulator, Timeline, Telegram's daily report,
the CLI, MCP, Prometheus and the API all have to agree with
``risk.eviction_order``. The fixture puts validators inside the line (low
emission), because a list that leaves validators out gives different places.
"""

import json
import re
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from prometheus_client import generate_latest  # noqa: E402
from typer.testing import CliRunner  # noqa: E402

from neuron_doctor import service  # noqa: E402
from neuron_doctor.cli import app as cli_app  # noqa: E402
from neuron_doctor.config import WatchTarget  # noqa: E402
from neuron_doctor.fake import SimulatedSubnet  # noqa: E402
from neuron_doctor.health import check  # noqa: E402
from neuron_doctor.mcp_server import _Local  # noqa: E402
from neuron_doctor.metrics import MetricsExporter  # noqa: E402
from neuron_doctor.monitor import Monitor  # noqa: E402
from neuron_doctor.notify import LogNotifier  # noqa: E402
from neuron_doctor.risk import eviction_order  # noqa: E402
from neuron_doctor.store import LineCache, Store  # noqa: E402
from neuron_doctor.web.api import create_app  # noqa: E402


@pytest.fixture
def recorded(tmp_path):
    sim = SimulatedSubnet(seed=5, registrations_every=300)
    sim.start_time = time.time() - 39 * 100 * 12
    path = tmp_path / "db.sqlite"
    with Store(path) as store:
        for _ in range(40):
            snap = sim.snapshot()
            miners = sorted(n.emission_rao for n in snap.neurons if not n.validator_permit)
            for i, n in enumerate(n for n in snap.neurons if n.validator_permit):
                n.emission_rao = miners[min(2 + 7 * i, len(miners) - 1)] - 1  # inside the line
            store.save(snap)
            sim.advance(100)
        snap = store.latest(sim.netuid)
    return path, sim, snap


def test_every_surface_gives_the_same_place(recorded, tmp_path):
    path, sim, snap = recorded
    line = eviction_order(snap)
    expected = {n.hotkey: (i + 1, len(line)) for i, n in enumerate(line)}
    assert any(n.validator_permit for n in line[:-1])  # validators really are inside the line
    picks = [line[0], line[2], line[len(line) // 2], line[-1]]
    picks += [n for n in line if n.validator_permit][:1]
    net = sim.netuid

    client = TestClient(create_app(str(path), per_minute=10_000))
    api_line = client.get(f"/api/line/{net}?top=50").json()["line"]
    for i, row in enumerate(api_line):
        assert expected[row["hotkey"]][0] == i + 1, "API line"

    with Store(path, read_only=True) as store:
        mcp = _Local(str(path))
        for n in picks:
            want = expected[n.hotkey]
            d = service.diagnosis(store, net, n.hotkey)
            assert (d["eviction_risk"]["rank"], d["eviction_risk"]["candidates"]) == want
            a = client.get(f"/api/diagnosis/{net}/{n.hotkey}").json()["eviction_risk"]
            assert (a["rank"], a["candidates"]) == want, "API diagnosis"
            m = mcp.diagnosis(net, n.hotkey)["eviction_risk"]
            assert (m["rank"], m["candidates"]) == want, "MCP"
            sim0 = service.survival(store, net, n.hotkey)
            base = next(s for s in sim0["scenarios"]
                        if s["emission_change_pct"] == 0 and s["rate_change_pct"] == 0)
            assert (base["rank"], base["candidates"]) == want, "simulator"
            r = check(snap, n.hotkey, order=line)
            assert (r.metrics["eviction_rank"], r.metrics["eviction_candidates"]) == want
            for places in (store.timeline_snapshots(net, n.hotkey, snap.block - 500,
                                                    snap.block)[1],
                           store.timeline_snapshots_cached(
                               net, n.hotkey, snap.block - 500, snap.block, LineCache())[1]):
                assert places[snap.block] == want, "Timeline"
            out = CliRunner().invoke(cli_app, ["check", str(net), n.hotkey, "--db", str(path),
                                               "--json"])
            assert out.exit_code == 0, out.output
            cli = json.loads(out.output)["metrics"]
            assert (cli["eviction_rank"], cli["eviction_candidates"]) == want, "CLI"

        ex = client.get("/api/examples").json()
        for pick in (p for p in ex.values() if p):
            assert (pick["rank"], pick["candidates"]) == expected[pick["hotkey"]], "home page"

        targets = [WatchTarget(net, n.hotkey, f"t{i}") for i, n in enumerate(picks)]
        mon = Monitor(store, targets, LogNotifier(), daily_report=False)
        report = mon.daily_report()
        for i, n in enumerate(picks):
            got = re.search(rf"^t{i}: .*?eviction rank (\d+)$", report, re.M)
            assert got and int(got.group(1)) == expected[n.hotkey][0], "Telegram daily report"

        exp = MetricsExporter(store, targets, [net])
        exp.update()
        text = generate_latest(exp.registry).decode()
        for i, n in enumerate(picks):
            labels = f'{{hotkey="{n.hotkey}",label="t{i}",netuid="{net}"}}'
            assert f"neuron_doctor_eviction_rank{labels} {float(expected[n.hotkey][0])}" in text
