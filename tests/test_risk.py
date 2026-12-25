from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.risk import (
    BLOCKS_PER_DAY,
    assess,
    eviction_order,
    immunity_left,
    owner_immune_uids,
    registrations_per_day,
)


def test_order_matches_who_the_simulator_actually_evicts():
    sim = SimulatedSubnet()
    sim.make_dark(12, sim.start_block + 50)
    checked = 0
    for reg_block in range(5_000_100, 5_003_100, sim.registrations_every):
        sim.advance(reg_block - 10 - sim.block)
        before = len(sim.events)
        predicted = eviction_order(sim.snapshot())[0].hotkey
        sim.advance(20)
        evicted = [e[2] for e in sim.events[before:] if e[1] == "deregistered"]
        assert evicted == [predicted]
        checked += 1
    assert checked == 10


def test_dark_miner_climbs_to_the_front_of_the_line():
    sim = SimulatedSubnet()
    victim = sim.make_dark(12, sim.start_block + 50)
    sim.advance(60)
    risk = assess(sim.snapshot(), victim)
    assert risk.registered and risk.rank == 1 and not risk.immune


def test_new_neuron_is_immune_and_has_no_rank():
    sim = SimulatedSubnet(immunity_period=5000)
    sim.advance(300)
    newest = [e for e in sim.events if e[1] == "registered"][-1][2]
    snap = sim.snapshot()
    risk = assess(snap, newest)
    assert risk.immune and risk.rank is None
    assert risk.immunity_blocks_left == immunity_left(snap.by_hotkey(newest), snap) > 0


def test_unregistered_hotkey():
    sim = SimulatedSubnet()
    risk = assess(sim.snapshot(), "5" + "x" * 47)
    assert not risk.registered and risk.rank is None


def test_owner_hotkey_is_protected():
    snap = SimulatedSubnet().snapshot()
    owner_uid = snap.by_hotkey(snap.owner_hotkey).uid
    assert owner_uid in owner_immune_uids(snap)
    assert owner_uid not in {n.uid for n in eviction_order(snap)}


def test_registration_rate_and_eta():
    sim = SimulatedSubnet(registrations_every=300, immunity_period=700)
    history = []
    for _ in range(int(3 * BLOCKS_PER_DAY / 100)):
        sim.advance(100)
        history.append(sim.snapshot())
    rate = registrations_per_day(history)
    assert 20 <= rate <= 26  # 24 per day by construction
    victim_rank2 = eviction_order(history[-1])[1]
    risk = assess(history[-1], victim_rank2.hotkey, history)
    assert risk.rank == 2 and 1.5 <= risk.eta_hours <= 2.5


def test_all_immune_subnet_still_has_an_eviction_order():
    from neuron_doctor.fake import SimulatedSubnet
    from neuron_doctor.risk import eviction_order, owner_immune_uids

    sim = SimulatedSubnet(seed=2)
    snap = sim.snapshot()
    for n in snap.neurons:
        n.block_at_registration = snap.block - 1  # everyone just registered
    order = eviction_order(snap)
    protected = owner_immune_uids(snap)
    assert len(order) == len([n for n in snap.neurons if n.uid not in protected])
    assert order[0].emission_rao == min(n.emission_rao for n in order)


def test_audit_finds_the_simulated_evictions_at_the_front_of_the_line(tmp_path):
    from neuron_doctor.audit import audit
    from neuron_doctor.fake import SimulatedSubnet

    sim = SimulatedSubnet(seed=4, registrations_every=300)
    snaps = []
    for _ in range(60):
        snaps.append(sim.snapshot())
        sim.advance(100)
    res = audit(snaps)
    s = res.summary()
    assert s["deregistrations"] > 0
    assert s["rank_when_last_seen_not_immune"].get("1", 0) >= s["by_category"]["not_immune"] - 1


def _snap_with(n_free: int, n_immune: int, **kw):
    import copy

    snap = SimulatedSubnet(max_uids=n_free + n_immune, n_validators=0).snapshot()
    snap = copy.copy(snap)
    snap.neurons = [copy.copy(n) for n in snap.neurons]
    for i, n in enumerate(snap.neurons):
        n.block_at_registration = (snap.block - snap.immunity_period - 10 if i < n_free
                                   else snap.block - 5)
        n.emission_rao = 1000 + i
    snap.owner_hotkey = snap.owner_coldkey = ""
    for k, v in kw.items():
        setattr(snap, k, v)
    return snap


def test_ten_or_fewer_non_immune_left_means_an_immune_one_goes():
    # subtensor prunes a non-immune neuron only while more than MinNonImmuneUids
    # (10) of them remain; otherwise the lowest-emission immune neuron goes.
    many = _snap_with(11, 5)
    assert all(immunity_left(n, many) == 0 for n in eviction_order(many))
    few = _snap_with(10, 5)
    line = eviction_order(few)
    assert len(line) == 5 and all(immunity_left(n, few) > 0 for n in line)
    custom = _snap_with(10, 5, hyperparams={"min_non_immune_uids": 3})
    assert all(immunity_left(n, custom) == 0 for n in eviction_order(custom))


def test_owner_immunity_goes_to_the_owner_coldkeys_oldest_registrations():
    snap = _snap_with(20, 0)
    cold = snap.neurons[5].coldkey
    for uid, reg in ((5, 100), (6, 50), (7, 70)):
        snap.neurons[uid].coldkey = cold
        snap.neurons[uid].block_at_registration = reg
        snap.neurons[uid].emission_rao = 10**9 * uid  # emission does not matter
    snap.owner_coldkey = cold
    snap.owner_immune_limit = 2
    assert owner_immune_uids(snap) == {6, 7}
    snap.owner_hotkey = snap.neurons[5].hotkey  # the owner hotkey takes the first slot
    assert owner_immune_uids(snap) == {5, 6}


def test_validators_stay_in_the_line():
    snap = SimulatedSubnet().snapshot()
    low = min(n.emission_rao for n in snap.neurons) - 1
    v = next(n for n in snap.neurons if n.validator_permit and n.hotkey != snap.owner_hotkey)
    v.emission_rao = max(low, 0)
    v.block_at_registration = snap.block - snap.immunity_period - 1
    assert eviction_order(snap)[0].uid == v.uid


def test_few_non_immune_and_no_immune_means_nobody_can_be_evicted():
    # subtensor returns no UID here, and a registration fails with NoNeuronIdAvailable.
    snap = _snap_with(10, 0)
    assert eviction_order(snap) == []
    risk = assess(snap, snap.neurons[0].hotkey)
    assert risk.rank is None and risk.candidates == 0
