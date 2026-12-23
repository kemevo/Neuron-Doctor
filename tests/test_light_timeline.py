"""The fast timeline loader must give exactly the timeline of the full snapshots."""

from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.store import Store
from neuron_doctor.timeline import build_timeline


def test_light_snapshots_give_the_same_timeline(tmp_path):
    sim = SimulatedSubnet(seed=5, registrations_every=150)
    path = tmp_path / "db.sqlite"
    with Store(path) as store:
        for _ in range(120):
            store.save(sim.snapshot())
            sim.advance(100)
        blocks = store.blocks(sim.netuid, None, None)
        full = [store.load(sim.netuid, b) for b in blocks]
        light = store.light_snapshots(sim.netuid, blocks[0], blocks[-1])
    assert [s.block for s in light] == [s.block for s in full]
    hotkeys = {n.hotkey for s in full for n in s.neurons}
    checked = 0
    for hk in sorted(hotkeys)[:80]:
        a = build_timeline(full, hk)
        b = build_timeline(light, hk)
        assert a == b, hk
        checked += bool(a)
    assert checked > 10
