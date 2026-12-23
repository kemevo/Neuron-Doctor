from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.rca import diagnose


def _run(sim, steps, every=100):
    snaps = []
    for _ in range(steps):
        snaps.append(sim.snapshot())
        sim.advance(every)
    return snaps


def test_dark_miner_root_cause_is_validators_and_axon():
    # slow churn so the miner survives long enough to be diagnosed
    sim = SimulatedSubnet(registrations_every=100_000, immunity_period=700, decay_blocks=600)
    hk = sim.hotkey_of(15)
    history = _run(sim, 30)  # ~25 h of healthy data
    sim.make_dark(15, sim.block)
    history += _run(sim, 10)
    d = diagnose(sim.snapshot(), hk, history)
    codes = [c.code for c in d.causes]
    assert "VALIDATORS_NOT_WEIGHTING" in codes and "AXON_NOT_SERVED" in codes
    vw = next(c for c in d.causes if c.code == "VALIDATORS_NOT_WEIGHTING")
    assert vw.confidence in {"high", "medium"} and vw.evidence
    assert all(c.evidence for c in d.causes)  # no cause without evidence
    assert d.own_change_pct is not None and d.own_change_pct < -90
    assert "SUBNET_WIDE_DROP" not in codes


def test_healthy_miner_has_no_causes():
    sim = SimulatedSubnet(registrations_every=100_000, seed=11)
    sim.set_quality(20, 5.0)
    history = _run(sim, 30)
    d = diagnose(sim.snapshot(), sim.hotkey_of(20), history)
    assert d.causes == []
    assert d.health.score == 100


def test_stale_validator_cause():
    sim = SimulatedSubnet(registrations_every=100_000)
    hk = sim.hotkey_of(2)
    history = _run(sim, 30)
    sim.make_stale(2, sim.block)
    history += _run(sim, 35)
    d = diagnose(sim.snapshot(), hk, history)
    assert d.role == "validator"
    assert "VALIDATOR_NOT_SETTING_WEIGHTS" in [c.code for c in d.causes]


def test_unregistered_hotkey_has_no_causes_but_health_says_why():
    sim = SimulatedSubnet()
    d = diagnose(sim.snapshot(), "5" + "z" * 47, [])
    assert d.causes == [] and d.health.findings[0].code == "NOT_REGISTERED"


def test_smaller_share_from_the_same_validators_is_not_blamed_on_validators():
    sim = SimulatedSubnet(registrations_every=100_000, seed=3)
    hk = sim.hotkey_of(15)
    history = _run(sim, 30)
    sim.set_quality(16, 40.0)  # another miner suddenly dominates the subnet
    history += _run(sim, 6)
    d = diagnose(sim.snapshot(), hk, history)
    assert "VALIDATORS_NOT_WEIGHTING" not in [c.code for c in d.causes]


def test_count_alone_is_not_called_outperformed():
    """Same number of validators but no drop in share: no 'outperformed' claim."""
    from neuron_doctor.fake import SimulatedSubnet
    from neuron_doctor.rca import diagnose

    sim = SimulatedSubnet(seed=5)
    history = []
    for _ in range(80):
        history.append(sim.snapshot())
        sim.advance(100)
    snap = sim.snapshot()
    miner = next(n for n in snap.neurons if not n.validator_permit and n.w_in_count)
    base = [s.by_uid(miner.uid) for s in history[:20]]
    miner.emission_rao = int(0.3 * min(b.emission_rao for b in base if b) or 1)
    miner.w_in_share = max(b.w_in_share or 0 for b in base if b)
    miner.w_in_count = max(b.w_in_count or 0 for b in base if b)
    d = diagnose(snap, miner.hotkey, history)
    assert "OUTPERFORMED" not in {c.code for c in d.causes}


def test_diagnose_handles_the_immunity_end_warning():
    from neuron_doctor.fake import SimulatedSubnet
    from neuron_doctor.rca import diagnose
    from neuron_doctor.risk import eviction_order

    sim = SimulatedSubnet(immunity_period=700, registrations_every=10_000)
    history = []
    for _ in range(10):
        history.append(sim.snapshot())
        sim.advance(100)
    snap = sim.snapshot()
    me = next(n for n in snap.neurons if not n.validator_permit)
    me.block_at_registration = snap.block - 700 + 300
    me.emission_rao = min(n.emission_rao for n in eviction_order(snap)) - 1
    d = diagnose(snap, me.hotkey, history)
    assert any(c.title == "Lowest emission when its immunity ends" for c in d.causes)


def test_reregistered_on_another_uid_is_recognised():
    from neuron_doctor.fake import SimulatedSubnet
    from neuron_doctor.rca import diagnose

    sim = SimulatedSubnet(seed=3, registrations_every=10_000)
    history = []
    for _ in range(30):
        history.append(sim.snapshot())
        sim.advance(100)
    snap = sim.snapshot()
    old = next(n for n in history[0].neurons if not n.validator_permit)
    newcomer = next(n for n in snap.neurons if not n.validator_permit and n.uid != old.uid)
    # the old hotkey comes back on another uid, freshly registered, unscored
    for n in snap.neurons:
        if n.hotkey == old.hotkey:
            n.hotkey = "5" * 47
    newcomer.hotkey = old.hotkey
    newcomer.block_at_registration = snap.block - 50
    newcomer.w_in_count, newcomer.incentive = 0, 0.0
    d = diagnose(snap, old.hotkey, history)
    codes = {c.code for c in d.causes}
    assert "REREGISTERED" in codes
    v = [c for c in d.causes if c.code == "VALIDATORS_NOT_WEIGHTING"]
    assert not v or v[0].title == "No validator has scored this miner since it registered"
