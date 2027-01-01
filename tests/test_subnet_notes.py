from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.health import check
from neuron_doctor.rca import diagnose


def _dark(netuid):
    sim = SimulatedSubnet(netuid=netuid, registrations_every=100_000)
    hk = sim.make_dark(15, sim.start_block)
    history = []
    for _ in range(12):
        history.append(sim.snapshot())
        sim.advance(300)
    return sim.snapshot(), hk, history


def test_subnet_32_advice_does_not_send_miners_to_the_axon_port():
    snap, hk, history = _dark(32)
    report = check(snap, hk, history=history)
    f = next(f for f in report.findings if f.code == "NO_VALIDATOR_WEIGHTS")
    assert "no longer query" in f.suggestion and "port is not the cause" in f.suggestion
    assert f.severity == "critical"  # the finding itself is unchanged
    d = diagnose(snap, hk, history)
    c = next(c for c in d.causes if c.code == "VALIDATORS_NOT_WEIGHTING")
    assert "Test the axon port" not in c.fix and "king" in c.explanation


def test_other_subnets_keep_the_generic_advice():
    snap, hk, history = _dark(13)
    f = next(f for f in check(snap, hk, history=history).findings
             if f.code == "NO_VALIDATOR_WEIGHTS")
    assert "Check the axon port" in f.suggestion
    c = next(c for c in diagnose(snap, hk, history).causes
             if c.code == "VALIDATORS_NOT_WEIGHTING")
    assert c.fix.startswith("Test the axon port")
    assert c.explanation.endswith("runs an outdated version.")
