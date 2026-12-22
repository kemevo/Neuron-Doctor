import json

from neuron_doctor.collector import Collector
from neuron_doctor.fake import FakeChain, SimulatedSubnet
from neuron_doctor.store import Store


def _collector(tmp_path, chain, netuids, **kw):
    store = Store(tmp_path / "db.sqlite")
    return store, Collector(
        chain, store, netuids, heartbeat_path=str(tmp_path / "hb.json"), **kw
    )


def test_collect_once_saves_each_subnet(tmp_path):
    chain = FakeChain([SimulatedSubnet(netuid=1), SimulatedSubnet(netuid=2, seed=3)])
    store, col = _collector(tmp_path, chain, [1, 2])
    assert col.collect_once() == {1: "saved", 2: "saved"}
    assert store.netuids() == [1, 2]
    hb = json.loads((tmp_path / "hb.json").read_text())
    assert hb["ok"] is True


def test_one_failing_subnet_does_not_stop_the_others(tmp_path):
    chain = FakeChain([SimulatedSubnet(netuid=1), SimulatedSubnet(netuid=2)], fail={2})
    store, col = _collector(tmp_path, chain, [1, 2])
    results = col.collect_once()
    assert results[1] == "saved"
    assert results[2].startswith("error")
    assert col.consecutive_failures == {1: 0, 2: 1}
    assert store.last_run()["ok"] == 0
    hb = json.loads((tmp_path / "hb.json").read_text())
    assert hb["ok"] is False


def test_same_block_twice_is_a_duplicate(tmp_path):
    chain = FakeChain([SimulatedSubnet(netuid=1)])
    store, col = _collector(tmp_path, chain, [1])
    col.collect_once()
    assert col.collect_once() == {1: "duplicate"}


def test_run_sleeps_between_cycles_and_stops(tmp_path):
    chain = FakeChain([SimulatedSubnet(netuid=1)])
    slept = []
    now = [1000.0]

    def fake_sleep(s):
        slept.append(s)
        now[0] += s
        if round(sum(slept)) % 1200 == 0:
            chain.step(100)

    store, col = _collector(
        tmp_path, chain, [1], interval_blocks=100, sleep=fake_sleep, clock=lambda: now[0]
    )
    col.run(max_cycles=3)
    assert store.stats()["snapshots"] == 3
    assert round(sum(slept)) == 2 * 100 * 12  # two waits between three cycles


def test_backfill_stops_when_node_has_no_history(tmp_path):
    chain = FakeChain([SimulatedSubnet(netuid=1)])
    store, col = _collector(tmp_path, chain, [1])
    assert col.backfill(1, days=1) == 0  # the fake has no archive: stops cleanly
    assert store.stats()["snapshots"] == 0


def test_no_netuids_is_an_error(tmp_path):
    import pytest

    with pytest.raises(ValueError):
        Collector(FakeChain([]), Store(":memory:"), [])
