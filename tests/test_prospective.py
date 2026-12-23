"""Prospective log: written as snapshots arrive, frozen rules, tamper-evident, scored later."""

import json

import pytest

from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.prospective import Recorder, read_log, score
from neuron_doctor.replay import replay
from neuron_doctor.store import Store


def _sim():
    sim = SimulatedSubnet(seed=7, registrations_every=300, immunity_period=1000,
                          decay_blocks=1200)
    sim.make_dark(12, sim.start_block + 3000)
    sim.make_dark(20, sim.start_block + 6000)
    return sim


def test_log_scores_like_the_replay_and_survives_a_restart(tmp_path):
    sim, db, out = _sim(), tmp_path / "db.sqlite", tmp_path / "pro"
    with Store(db) as store:
        store.save(sim.snapshot())  # the start: everything after it is "unseen"
    rec = Recorder(str(db), str(out), [sim.netuid], "abc123")
    rec.start()
    for i in range(150):
        sim.advance(100)
        with Store(db) as store:
            store.save(sim.snapshot())
        if i == 70:  # restart halfway: state is rebuilt, nothing logged twice
            rec = Recorder(str(db), str(out), [sim.netuid], "abc123")
            rec.start()
        rec.poll()
    recs, intact = read_log(out / "log.jsonl")
    assert intact
    assert len([r for r in recs if r["type"] == "snapshot"]) == 150
    s = score(str(out))
    assert s["totals"]["evaluated"] > 0 and s["totals"]["recall"] >= 0.8
    # Same engine over the same snapshots: same warnings as the replay.
    with Store(db) as store:
        snaps = list(store.iter_snapshots(sim.netuid))
    res = replay(snaps)
    opened = sorted((a.hotkey, a.block) for a in res.alerts
                    if a.code == "EVICTION_RISK" and a.kind == "open" and a.block > snaps[0].block)
    logged = sorted((r["hotkey"], r["block"]) for r in recs
                    if r["type"] == "warning" and r["kind"] == "open")
    assert logged == opened


def test_warnings_open_at_the_start_are_logged_once(tmp_path):
    sim, db, out = _sim(), tmp_path / "db.sqlite", tmp_path / "pro"
    with Store(db) as store:
        for _ in range(80):  # history before the start: the warm-up opens warnings
            store.save(sim.snapshot())
            sim.advance(100)
    rec = Recorder(str(db), str(out), [sim.netuid], "abc123")
    rec.start()
    first = [r for r in read_log(out / "log.jsonl")[0] if r["kind"] == "open_at_start"] \
        if (out / "log.jsonl").exists() else []
    assert first, "the warm-up should leave some eviction warning open"
    Recorder(str(db), str(out), [sim.netuid], "abc123").start()  # restart: not logged again
    again = [r for r in read_log(out / "log.jsonl")[0] if r["kind"] == "open_at_start"]
    assert len(again) == len(first)


def test_frozen_rules_and_a_broken_chain_are_caught(tmp_path):
    sim, db, out = _sim(), tmp_path / "db.sqlite", tmp_path / "pro"
    with Store(db) as store:
        for _ in range(5):
            store.save(sim.snapshot())
            sim.advance(100)
    Recorder(str(db), str(out), [sim.netuid], "abc123").start()
    with pytest.raises(SystemExit):
        Recorder(str(db), str(out), [sim.netuid], "other").start()
    rec = Recorder(str(db), str(out), [sim.netuid], "abc123")
    rec.start()
    with Store(db) as store:
        store.save(sim.snapshot())
    rec.poll()
    lines = (out / "log.jsonl").read_text().splitlines()
    first = json.loads(lines[0])
    first["block"] += 1
    lines[0] = json.dumps(first)
    (out / "log.jsonl").write_text("\n".join(lines) + "\n")
    assert read_log(out / "log.jsonl")[1] is False


def test_web_serves_the_prospective_score(tmp_path):
    from fastapi.testclient import TestClient

    from neuron_doctor.web.api import create_app

    sim, db, out = _sim(), tmp_path / "db.sqlite", tmp_path / "pro"
    with Store(db) as store:
        store.save(sim.snapshot())
    rec = Recorder(str(db), str(out), [sim.netuid], "abc123")
    rec.start()
    with Store(db) as store:
        for _ in range(3):
            sim.advance(100)
            store.save(sim.snapshot())
    rec.poll()
    c = TestClient(create_app(str(db), prospective_path=str(out), per_minute=1000))
    p = c.get("/api/prospective").json()
    assert p["engine_commit"] == "abc123" and p["log_intact"] is True
    bare = TestClient(create_app(str(db), per_minute=1000))
    assert bare.get("/api/prospective").status_code == 404
