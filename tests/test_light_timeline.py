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
        hotkeys = {n.hotkey for s in full for n in s.neurons}
        checked = places_seen = 0
        for hk in sorted(hotkeys)[:80]:
            light, places = store.timeline_snapshots(sim.netuid, hk, blocks[0], blocks[-1])
            assert [s.block for s in light] == [s.block for s in full]
            a = build_timeline(full, hk)
            b = build_timeline(light, hk, places)
            assert a == b, hk
            checked += bool(a)
            places_seen += any(p[0] is not None and p[0] <= 3 for p in places.values())
    assert checked > 10 and places_seen > 0
