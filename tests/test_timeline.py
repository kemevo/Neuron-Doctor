from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.timeline import build_timeline, deregistrations


def _record(sim, steps, every=50):
    snaps = []
    for _ in range(steps):
        snaps.append(sim.snapshot())
        sim.advance(every)
    return snaps


def test_timeline_of_a_miner_that_goes_dark_and_is_evicted():
    sim = SimulatedSubnet(registrations_every=300)
    sim.advance(350)  # past the first registration so uid 12 is not evicted early
    hk = sim.make_dark(12, sim.block + 200)
    snaps = _record(sim, 20)
    kinds = [e.kind for e in build_timeline(snaps, hk)]
    assert kinds[0] == "registered"
    for expected in ("incentive_drop", "weights_lost", "axon_removed",
                     "entered_eviction_zone", "deregistered"):
        assert expected in kinds
    # cause before effect
    assert kinds.index("incentive_drop") < kinds.index("deregistered")
    assert kinds.index("entered_eviction_zone") < kinds.index("deregistered")


def test_deregistrations_match_simulator_ground_truth():
    sim = SimulatedSubnet(registrations_every=300)
    snaps = _record(sim, 40)
    found = {d.hotkey for d in deregistrations(snaps)}
    truth = {e[2] for e in sim.events if e[1] == "deregistered" and e[0] <= snaps[-1].block}
    assert found == truth and found


def test_timeline_is_deterministic():
    def run():
        sim = SimulatedSubnet()
        hk = sim.make_dark(9, sim.start_block + 400)
        return [(e.block, e.kind) for e in build_timeline(_record(sim, 15), hk)]

    assert run() == run()
