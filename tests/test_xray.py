from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.store import Store, pack_weights, unpack_weights
from neuron_doctor.xray import STOPPED, xray


def test_pack_round_trip_keeps_four_decimals():
    row = {3: 0.5, 7: 0.25, 9: 0.25}
    back = unpack_weights(pack_weights(row))
    assert set(back) == {3, 7, 9}
    assert all(abs(back[k] - row[k]) < 1e-4 for k in row)


def _record(tmp_path, script):
    sim = SimulatedSubnet(seed=11, registrations_every=10_000)
    script(sim)
    store = Store(tmp_path / "db.sqlite")
    for _ in range(40):
        store.save(sim.snapshot())
        sim.advance(100)
    return sim, store


def test_xray_names_the_validator_that_dropped_the_miner(tmp_path):
    def script(sim):
        script.hk = sim.drop_weight(1, 10, sim.start_block + 3000)

    sim, store = _record(tmp_path, script)
    x = xray(store, sim.netuid, script.hk, window_blocks=4000)
    stopped = x.stopped
    assert [v.uid for v in stopped] == [1]
    assert "dropped this one" in stopped[0].reason
    assert 0 < stopped[0].share_of_previous_weight < 1
    assert "1 validator stopped" in x.headline()


def test_xray_tells_a_validator_that_stopped_for_everyone(tmp_path):
    def script(sim):
        sim.make_stale(2, sim.start_block + 3000)
        script.hk = sim.hotkey_of(12)

    sim, store = _record(tmp_path, script)
    x = xray(store, sim.netuid, script.hk, window_blocks=4000)
    v = next(v for v in x.validators if v.uid == 2)
    assert v.status == STOPPED and "every miner" in v.reason


def test_xray_without_weights_says_so(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    sim = SimulatedSubnet()
    snap = sim.snapshot()
    snap.weights = None
    store.save(snap)
    assert "No validator weights" in xray(store, sim.netuid, sim.hotkey_of(10)).headline()
