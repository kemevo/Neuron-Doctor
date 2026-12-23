from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.store import Store


def test_roundtrip_preserves_every_field(tmp_path):
    sim = SimulatedSubnet()
    snap = sim.snapshot()
    with Store(tmp_path / "db.sqlite") as store:
        assert store.save(snap) is True
        loaded = store.load(sim.netuid, snap.block)
    assert loaded is not None
    assert loaded.meta_dict() == snap.meta_dict()
    assert [n.to_dict() for n in loaded.neurons] == [n.to_dict() for n in snap.neurons]


def test_duplicate_block_is_ignored(tmp_path):
    sim = SimulatedSubnet()
    snap = sim.snapshot()
    with Store(tmp_path / "db.sqlite") as store:
        assert store.save(snap)
        assert store.save(snap) is False
        assert store.stats()["snapshots"] == 1


def test_latest_and_ranges(tmp_path):
    sim = SimulatedSubnet()
    blocks = []
    with Store(tmp_path / "db.sqlite") as store:
        for _ in range(5):
            store.save(sim.snapshot())
            blocks.append(sim.block)
            sim.advance(100)
        assert store.blocks(sim.netuid) == blocks
        assert store.latest(sim.netuid).block == blocks[-1]
        assert store.latest(sim.netuid, at_or_before=blocks[2] + 50).block == blocks[2]
        assert store.blocks(sim.netuid, blocks[1], blocks[3]) == blocks[1:4]
        assert [s.block for s in store.iter_snapshots(sim.netuid)] == blocks


def test_hotkey_history_follows_one_hotkey(tmp_path):
    sim = SimulatedSubnet()
    hotkey = sim.hotkey_of(5)
    with Store(tmp_path / "db.sqlite") as store:
        for _ in range(3):
            store.save(sim.snapshot())
            sim.advance(100)
        history = store.hotkey_history(sim.netuid, hotkey)
    assert len(history) == 3
    assert all(rec.hotkey == hotkey and rec.uid == 5 for _, rec in history)


def test_in_memory_store_works():
    with Store(":memory:") as store:
        assert store.netuids() == []
        assert store.latest(1) is None


def test_sql_registration_rate_matches_python(tmp_path):
    from neuron_doctor.risk import registrations_per_day

    sim = SimulatedSubnet(registrations_every=300)
    snaps = []
    with Store(tmp_path / "db.sqlite") as store:
        for _ in range(80):
            snap = sim.snapshot()
            store.save(snap)
            snaps.append(snap)
            sim.advance(100)
        head = snaps[-1].block
        assert abs(store.registrations_per_day(99, head) - registrations_per_day(snaps)) < 1e-9
        sampled = store.sample(99, snaps[0].block, head, 600)
        assert sampled[-1].block == head and len(sampled) < len(snaps) / 4
