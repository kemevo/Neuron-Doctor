from neuron_doctor.fake import SimulatedSubnet


def test_simulation_is_deterministic():
    a, b = SimulatedSubnet(seed=1), SimulatedSubnet(seed=1)
    for sim in (a, b):
        sim.make_dark(10, sim.start_block + 500)
        sim.advance(5000)
    rows_a = [n.to_dict() for n in a.snapshot().neurons]
    assert rows_a == [n.to_dict() for n in b.snapshot().neurons]
    assert a.events == b.events


def test_dark_miner_is_eventually_evicted_by_the_chain_rule():
    sim = SimulatedSubnet()
    victim = sim.make_dark(10, sim.start_block + 100)
    sim.advance(3000)
    dereg = [e for e in sim.events if e[1] == "deregistered"]
    assert dereg and dereg[0][2] == victim  # zero emission is evicted first


def test_new_registrations_are_immune():
    sim = SimulatedSubnet(registrations_every=100, immunity_period=10_000)
    sim.advance(1000)
    registered = {e[2] for e in sim.events if e[1] == "registered"}
    deregistered = {e[2] for e in sim.events if e[1] == "deregistered"}
    assert not registered & deregistered
