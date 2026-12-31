import json

import pytest

from neuron_doctor.fake import FakeChain, SimulatedSubnet
from neuron_doctor.ondemand import (
    COLLECTOR_INTERVAL_S,
    MODE_CONTINUOUS,
    MODE_ON_DEMAND,
    Busy,
    OnDemand,
)
from neuron_doctor.store import Store


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def make(recorded=(), heartbeat=None, **kw):
    sim = SimulatedSubnet(netuid=77, max_uids=32, registrations_every=100)
    for _ in range(40):
        sim.advance(100)  # fill the subnet so the eviction line exists
    chain = FakeChain([sim])
    clock = Clock()
    od = OnDemand(lambda: chain, recorded=lambda: set(recorded), clock=clock,
                  heartbeat_path=heartbeat, **kw)
    return od, chain, clock, sim


def test_answers_from_one_snapshot_and_says_what_it_cannot_show():
    od, chain, _, sim = make()
    hk = sim.hotkey_of(20)
    out = od.diagnose(77, hk)
    assert out["mode"] == MODE_ON_DEMAND and out["coverage"] == "one snapshot, no history"
    assert out["line"] and out["subnet"]["eviction_candidates"] >= len(out["line"])
    assert out["hotkey"]["registered"] and out["hotkey"]["uid"] == 20
    assert any("time until eviction" in x for x in out["not_shown"])
    assert "eta_hours" not in json.dumps(out)  # nothing that needs the registration rate
    assert chain.calls == 1


def test_a_recorded_subnet_is_not_read_from_the_chain():
    od, chain, _, sim = make(recorded={77})
    out = od.diagnose(77, sim.hotkey_of(3))
    assert out["mode"] == MODE_CONTINUOUS and out["api"].startswith("/api/diagnosis/77/")
    assert chain.calls == 0


def test_each_subnet_is_read_once_per_twenty_minutes():
    od, chain, clock, _ = make()
    od.diagnose(77)
    clock.t += 19 * 60
    again = od.diagnose(77)
    assert chain.calls == 1 and again["from_cache"] and again["age_minutes"] == 19.0
    clock.t += 2 * 60
    od.diagnose(77)
    assert chain.calls == 2


def test_at_most_twenty_new_reads_an_hour():
    od, chain, clock, _ = make(cache_seconds=0)
    for _ in range(20):
        od.diagnose(77)
        clock.t += 60
    with pytest.raises(Busy) as e:
        od.diagnose(77)
    assert chain.calls == 20 and e.value.retry_after > 0
    clock.t += 3600
    od.diagnose(77)
    assert chain.calls == 21


def test_the_collector_goes_first(tmp_path):
    beat = tmp_path / "heartbeat.json"
    od, chain, clock, _ = make(heartbeat=str(beat))
    beat.write_text(json.dumps({"at": clock.t - (COLLECTOR_INTERVAL_S - 30), "ok": True}))
    with pytest.raises(Busy, match="collector"):
        od.diagnose(77)
    beat.write_text(json.dumps({"at": clock.t - 120, "ok": False}))
    with pytest.raises(Busy, match="failed read"):
        od.diagnose(77)
    beat.write_text(json.dumps({"at": clock.t - 120, "ok": True}))
    od.diagnose(77)
    assert chain.calls == 1


def test_bad_input_and_missing_subnets():
    od, chain, _, _ = make()
    assert od.diagnose(0)["status"] == 400
    assert od.diagnose(77, "not-a-hotkey")["status"] == 400
    assert od.diagnose(55)["status"] == 404
    assert chain.calls == 1


def test_stats_are_anonymous_counts_per_subnet():
    od, _, _, sim = make()
    od.diagnose(77, sim.hotkey_of(5))
    od.diagnose(77)
    s = od.stats()
    assert s["per_subnet"] == [{"netuid": 77, "requests": 2, "chain_reads": 1,
                                "answered_from_cache": 1}]
    assert sim.hotkey_of(5) not in json.dumps(s)


def test_web_endpoint(tmp_path):
    from fastapi.testclient import TestClient

    from neuron_doctor.web.api import create_app

    path = tmp_path / "db.sqlite"
    rec = SimulatedSubnet(netuid=13)
    with Store(path) as store:
        store.save(rec.snapshot())
    od, _, _, sim = make(recorded={13}, cache_seconds=0, reads_per_hour=1)
    c = TestClient(create_app(str(path), per_minute=1000, ondemand=od))
    r = c.get(f"/api/ondemand/77?hotkey={sim.hotkey_of(9)}")
    assert r.status_code == 200 and r.json()["hotkey"]["uid"] == 9
    assert r.headers["cache-control"] == "no-store"
    busy = c.get("/api/ondemand/77")
    assert busy.status_code == 503 and int(busy.headers["retry-after"]) > 0
    assert c.get("/api/ondemand/13").json()["mode"] == MODE_CONTINUOUS
    assert c.get("/api/ondemand-stats").json()["reads_last_hour"] == 1
    off = TestClient(create_app(str(path), per_minute=1000))
    assert off.get("/api/ondemand/77").status_code == 404
