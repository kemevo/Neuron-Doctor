"""Validator concentration, registration hours, compare and historical diagnosis."""

import time

import pytest

from neuron_doctor import analytics
from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.risk import eviction_order
from neuron_doctor.store import Store
from neuron_doctor.xray import concentration, xray


def test_concentration_of_equal_and_lopsided_support():
    even = concentration([1] * 8)
    assert even["hhi"] == 0.125 and even["effective"] == 8.0 and even["level"] == "low"
    lop = concentration([80, 5, 4, 3, 3, 2, 2, 1])
    assert lop["top1"] == 0.8 and lop["top3"] == 0.89
    assert lop["hhi"] == pytest.approx(0.6468, abs=1e-4)
    assert lop["effective"] == pytest.approx(1.55, abs=0.01) and lop["level"] == "high"
    none = concentration([0, 0])
    assert none["validators"] == 0 and none["effective"] is None


def _db(tmp_path, steps=40, every=300):
    sim = SimulatedSubnet(seed=9, registrations_every=every)
    sim.start_time = time.time() - (steps - 1) * 100 * 12
    path = tmp_path / "db.sqlite"
    with Store(path) as store:
        for _ in range(steps):
            store.save(sim.snapshot())
            sim.advance(100)
    return sim, path


def test_xray_gives_support_shares_and_concentration(tmp_path):
    sim, path = _db(tmp_path)
    with Store(path) as store:
        snap = store.latest(sim.netuid)
        miner = next(n for n in snap.neurons if not n.validator_permit)
        x = xray(store, sim.netuid, miner.hotkey)
    now = [v.share_now for v in x.validators]
    assert sum(now) == pytest.approx(1.0)
    assert x.concentration_now["validators"] == sum(1 for s in now if s > 0)
    assert x.concentration_now["effective"] <= x.concentration_now["validators"]


def test_registration_hours_count_each_registration_once(tmp_path):
    sim, path = _db(tmp_path, steps=60, every=300)
    with Store(path) as store:
        out = analytics.registration_hours(store, sim.netuid)
        times = store.snapshot_times(sim.netuid)
    # 60 snapshots 100 blocks apart, one registration every 300 blocks, each seen in
    # several snapshots but counted once.
    span = times[-1][0] - times[0][0]
    assert abs(out["registrations"] - span // 300) <= 1
    assert out["observed_hours"] == out["total_hours"]
    assert sum(h["registrations"] for h in out["hours"]) == out["registrations"]


def test_hours_inside_a_collector_gap_are_unobserved_not_zero(tmp_path):
    sim = SimulatedSubnet(seed=9, registrations_every=300)
    path = tmp_path / "db.sqlite"
    with Store(path) as store:
        for i in range(80):
            if not 30 <= i < 60:  # 30 snapshots (10 hours) never collected
                store.save(sim.snapshot())
            sim.advance(100)
        out = analytics.registration_hours(store, sim.netuid)
    unobserved = [h for h in out["hours"] if not h["observed"]]
    assert len(unobserved) >= 8
    assert out["observed_hours"] < out["total_hours"]


@pytest.fixture
def client(tmp_path):
    from fastapi.testclient import TestClient

    from neuron_doctor.web.api import create_app

    sim, path = _db(tmp_path)
    with Store(path) as store:
        snap = store.latest(sim.netuid)
        first = store.blocks(sim.netuid)[0]
    return TestClient(create_app(str(path), per_minute=1000)), sim, snap, first


def test_compare_two_miners_and_reference_groups(client):
    c, sim, snap, _ = client
    order = eviction_order(snap)
    a, b = order[0].hotkey, order[-1].hotkey
    r = c.get(f"/api/compare/{sim.netuid}?a={a}&b={b}").json()
    assert r["a"]["hotkey"] == a and r["b"]["hotkey"] == b and r["block"] == snap.block
    assert r["a"]["rank"] == 1
    g = r["groups"]
    assert g["subnet_median"]["count"] > g["top_10pct"]["count"] >= 1
    assert g["just_outside_warning_zone"]["count"] >= 1
    assert "effective" in r["a"]["concentration"]
    assert c.get(f"/api/compare/{sim.netuid}?a={'5' * 47}").status_code == 404


def test_historical_diagnosis_and_missing_block(client):
    c, sim, snap, first = client
    hk = eviction_order(snap)[0].hotkey
    live = c.get(f"/api/diagnosis/{sim.netuid}/{hk}").json()
    assert live["historical"] is None and live["block"] == snap.block
    old = c.get(f"/api/diagnosis/{sim.netuid}/{hk}?block={first + 1000}").json()
    assert old["historical"]["block"] <= first + 1000 and old["block"] < snap.block
    gone = c.get(f"/api/diagnosis/{sim.netuid}/{hk}?block={first - 1}")
    assert gone.status_code == 404 and "recording starts at block" in gone.json()["detail"]


def test_registration_endpoint(client):
    c, sim, _, _ = client
    r = c.get(f"/api/subnet/{sim.netuid}/registrations").json()
    assert r["hours"] and r["registrations"] > 0


def test_timeline_marks_stretches_without_snapshots(tmp_path):
    from neuron_doctor import service

    sim = SimulatedSubnet(seed=9, registrations_every=300)
    path = tmp_path / "db.sqlite"
    with Store(path) as store:
        for i in range(60):
            if not 20 <= i < 35:
                store.save(sim.snapshot())
            sim.advance(100)
        snap = store.latest(sim.netuid)
        t = service.timeline(store, sim.netuid, snap.neurons[5].hotkey, days=30)
    gaps = [e for e in t["events"] if e["kind"] == "no_data"]
    assert len(gaps) == 1 and gaps[0]["detail"]["hours"] > 4
    assert [e["block"] for e in t["events"]] == sorted(e["block"] for e in t["events"])


def test_xray_gives_the_subnet_usual_concentration(client):
    c, sim, snap, _ = client
    miner = next(n for n in snap.neurons if not n.validator_permit)
    x = c.get(f"/api/xray/{sim.netuid}/{miner.hotkey}").json()
    sc = x["subnet_concentration"]
    assert sc["miners"] > 0 and sc["median_effective"] >= 1


def test_warning_stage_is_preliminary_then_confirmed(tmp_path):
    from neuron_doctor import service
    from neuron_doctor.health import check

    sim = SimulatedSubnet(seed=9, registrations_every=300)
    path = tmp_path / "db.sqlite"
    stages = []
    with Store(path) as store:
        for _ in range(60):
            store.save(sim.snapshot())
            sim.advance(100)
            snap = store.latest(sim.netuid)
            order = eviction_order(snap)
            hk = order[2].hotkey  # third in line: a warning (rank <= 3) unless critical
            if check(snap, hk, order=order).eviction_risk["level"] == "warn":
                stages.append(service.diagnosis(store, sim.netuid, hk)["eviction_risk"]["stage"])
        rows = service.subnet_neurons(store, sim.netuid)["neurons"]
    assert "confirmed" in stages
    assert {r["warning_stage"] for r in rows if r["eviction_risk"] == "warn"} <= {
        "preliminary", "confirmed"}
    assert all(r["warning_stage"] == "critical" for r in rows if r["eviction_risk"] == "critical")
