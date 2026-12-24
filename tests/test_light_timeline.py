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


def test_cached_line_gives_the_same_timeline(tmp_path):
    """The per-process eviction-line cache must not change a single event."""
    from neuron_doctor.store import LineCache, _line_of, _place_in_line

    sim = SimulatedSubnet(seed=11, registrations_every=120)
    path = tmp_path / "db.sqlite"
    with Store(path) as store:
        for _ in range(100):
            store.save(sim.snapshot())
            sim.advance(100)
        blocks = store.blocks(sim.netuid, None, None)
        cache = LineCache()
        hotkeys = sorted({n.hotkey for b in blocks for n in store.load(sim.netuid, b).neurons})
        events = 0
        for hk in hotkeys[:120]:
            a = store.timeline_snapshots(sim.netuid, hk, blocks[0], blocks[-1])
            b = store.timeline_snapshots_cached(sim.netuid, hk, blocks[0], blocks[-1], cache)
            assert [s.block for s in a[0]] == [s.block for s in b[0]]
            assert a[1] == b[1], hk
            assert build_timeline(a[0], hk, a[1]) == build_timeline(b[0], hk, b[1]), hk
            events += len(build_timeline(b[0], hk, b[1]))
        assert events > 20
        # Every UID's place from the one-pass line matches the per-UID rule.
        snap = store.load(sim.netuid, blocks[-1])
        group = [(0, None, n.uid, n.hotkey, n.coldkey, None, n.block_at_registration, None,
                  n.emission_rao) for n in snap.neurons]
        by_uid, free = _line_of(snap, group)
        for n in snap.neurons:
            place, size = _place_in_line(snap, group, n.uid)
            assert (by_uid[n.uid] or None, free) == (place, size)


def test_line_cache_drops_old_snapshots(tmp_path):
    from neuron_doctor.store import LineCache

    sim = SimulatedSubnet(seed=3)
    with Store(tmp_path / "db.sqlite") as store:
        for _ in range(10):
            store.save(sim.snapshot())
            sim.advance(100)
        ids = [r[0] for r in store._conn.execute("SELECT id FROM snapshots ORDER BY block")]
        cache = LineCache(keep_blocks=450)
        assert cache.fill(store, sim.netuid, ids) == 10
        assert len(cache) == 5          # blocks more than 450 behind the newest are dropped
        assert cache.fill(store, sim.netuid, ids[-3:]) == 0
