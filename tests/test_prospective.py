"""Prospective log: written as snapshots arrive, frozen rules, tamper-evident, scored later."""

import json
import time

import pytest

from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.prospective import Recorder, read_log, score
from neuron_doctor.replay import replay
from neuron_doctor.store import Store


def _sim(start_time=None):
    sim = SimulatedSubnet(seed=7, registrations_every=300, immunity_period=1000,
                          decay_blocks=1200)
    if start_time is not None:
        sim.start_time = start_time
    sim.make_dark(12, sim.start_block + 3000)
    sim.make_dark(20, sim.start_block + 6000)
    return sim


def test_log_scores_like_the_replay_and_survives_a_restart(tmp_path):
    # Snapshot times in the future: every warning is written before its eviction.
    sim, db, out = _sim(time.time() + 10**8), tmp_path / "db.sqlite", tmp_path / "pro"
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


# --- several subnets, crashes ------------------------------------------------

STRIP = ("seq", "logged_at", "prev", "hash")


def _subnets(netuids, db, before=80):
    sims = [SimulatedSubnet(netuid=n, seed=n, registrations_every=300, immunity_period=1000,
                            decay_blocks=1200) for n in netuids]
    for i, sim in enumerate(sims):
        sim.make_dark(10 + i, sim.start_block + 4000)
    with Store(db) as store:
        for _ in range(before):
            for sim in sims:
                store.save(sim.snapshot())
                sim.advance(100)
    return sims


def _feed(sims, db, steps):
    with Store(db) as store:
        for _ in range(steps):
            for sim in sims:
                sim.advance(100)
                store.save(sim.snapshot())


def _plain(out):
    return [{k: v for k, v in r.items() if k not in STRIP} for r in read_log(out / "log.jsonl")[0]]


def test_every_subnet_logs_its_own_standing_warnings(tmp_path):
    db, out = tmp_path / "db.sqlite", tmp_path / "pro"
    _subnets([13, 32, 61], db)
    Recorder(str(db), str(out), [13, 32, 61], "abc123").start()
    standing = [r for r in read_log(out / "log.jsonl")[0] if r["kind"] == "open_at_start"]
    per = {n: sum(r["netuid"] == n for r in standing) for n in (13, 32, 61)}
    assert all(per.values()), per  # 7ecc63e logged only the first subnet's
    # The same as each subnet recorded on its own.
    for n in (13, 32, 61):
        alone = tmp_path / f"alone-{n}"
        Recorder(str(db), str(alone), [n], "abc123").start()
        assert len(read_log(alone / "log.jsonl")[0]) == per[n]
    Recorder(str(db), str(out), [13, 32, 61], "abc123").start()  # restart: nothing again
    assert len([r for r in read_log(out / "log.jsonl")[0]
                if r["kind"] == "open_at_start"]) == len(standing)


def test_a_first_subnet_with_nothing_open_does_not_hide_the_others(tmp_path):
    db, out = tmp_path / "db.sqlite", tmp_path / "pro"
    _subnets([32, 61], db)
    # Subnet 7 is listed first and has no data, so it logs nothing at the start.
    Recorder(str(db), str(out), [7, 32, 61], "abc123").start()
    nets = {r["netuid"] for r in read_log(out / "log.jsonl")[0] if r["kind"] == "open_at_start"}
    assert nets == {32, 61}


@pytest.mark.parametrize("cut", [1, 2, "torn"])
def test_a_crash_inside_a_snapshot_leaves_no_duplicate(tmp_path, monkeypatch, cut):
    """Killed while writing one snapshot's records, then restarted: same log as no crash."""
    from neuron_doctor import prospective as pro

    db, clean, out = tmp_path / "db.sqlite", tmp_path / "clean", tmp_path / "pro"
    sims = _subnets([13, 32], db, before=40)
    a = Recorder(str(db), str(clean), [13, 32], "abc123")
    b = Recorder(str(db), str(out), [13, 32], "abc123")
    a.start()
    b.start()
    real = pro.Log.write_many
    crashed = {"done": False}

    def dying(self, recs):
        # Die in the first snapshot that has more than the completion record.
        if crashed["done"] or self.path.parent != out or len(recs) < 3:
            return real(self, recs)
        crashed["done"] = True
        if cut == "torn":  # half a line on disk, as a power cut can leave
            real(self, recs[:1])
            with self.path.open("a") as f:
                f.write('{"seq": 9')
        else:
            real(self, recs[:cut])
        raise KeyboardInterrupt

    monkeypatch.setattr(pro.Log, "write_many", dying)
    for _ in range(60):
        _feed(sims, db, 1)
        a.poll()
        try:
            b.poll()
        except KeyboardInterrupt:
            b = Recorder(str(db), str(out), [13, 32], "abc123")
            b.start()
            b.poll()
    assert crashed["done"], "the test never reached a snapshot with records to cut"
    recs, intact = read_log(out / "log.jsonl")
    assert intact
    assert _plain(out) == _plain(clean)
    assert score(str(out))["totals"] == score(str(clean))["totals"]


def test_score_measures_how_late_warnings_were_written(tmp_path):
    sim, db, out = _sim(), tmp_path / "db.sqlite", tmp_path / "pro"
    with Store(db) as store:
        store.save(sim.snapshot())
    rec = Recorder(str(db), str(out), [sim.netuid], "abc123")
    rec.start()
    for _ in range(150):
        sim.advance(100)
        with Store(db) as store:
            store.save(sim.snapshot())
    rec.poll()  # all at once, long after the snapshots' own times
    s = score(str(out))
    d = s["writing_delay_minutes"]
    assert d and d["count"] > 0 and d["median"] > 0
    # Every warning was written after its eviction had happened: none of them counts.
    assert s["totals"]["evaluated"] > 0 and s["totals"]["warned"] == 0
    assert s["warnings_written_after_the_eviction"] > 0
    assert s["eviction_time_from_next_snapshot"] == s["totals"]["evaluated"]


def test_a_warning_written_after_the_exact_eviction_block_does_not_count(tmp_path):
    from neuron_doctor.prospective import eviction_blocks_from

    now = time.time()
    # The snapshots are timed so that the last ones are written about 10 minutes late.
    sim = _sim(now - 150 * 100 * 12 + 600)
    db, out = tmp_path / "db.sqlite", tmp_path / "pro"
    with Store(db) as store:
        store.save(sim.snapshot())
    rec = Recorder(str(db), str(out), [sim.netuid], "abc123")
    rec.start()
    for _ in range(150):
        sim.advance(100)
        with Store(db) as store:
            store.save(sim.snapshot())
    rec.poll()
    with Store(db) as store:
        exact = score(str(out), eviction_blocks_from(store))
    assert exact["eviction_time_from_next_snapshot"] == 0
    loose = score(str(out))
    # Timing each eviction by its exact block never credits more warnings.
    assert exact["totals"]["warned"] <= loose["totals"]["warned"]
