from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.health import CRITICAL, check


def codes(report):
    return {f.code for f in report.findings}


def test_healthy_miner_has_no_findings():
    sim = SimulatedSubnet(seed=11)
    sim.set_quality(20, 5.0)  # clearly a top miner
    sim.advance(100)
    report = check(sim.snapshot(), sim.hotkey_of(20))
    assert report.role == "miner"
    assert report.findings == []
    assert report.score == 100


def test_dark_miner_gets_evidence_backed_findings():
    sim = SimulatedSubnet()
    hk = sim.make_dark(12, sim.start_block + 10)
    sim.advance(50)
    report = check(sim.snapshot(), hk)
    assert {"ZERO_INCENTIVE", "NO_VALIDATOR_WEIGHTS", "AXON_NOT_SERVED", "EVICTION_RISK"} <= codes(
        report
    )
    evict = next(f for f in report.findings if f.code == "EVICTION_RISK")
    assert evict.severity == CRITICAL and evict.evidence["rank"] == 1
    assert all("block" in f.evidence for f in report.findings)
    assert report.score == 0


def test_evicted_hotkey_reports_last_seen_block():
    sim = SimulatedSubnet()
    hk = sim.make_dark(12, sim.start_block + 10)
    history = []
    for _ in range(4):
        history.append(sim.snapshot())
        sim.advance(50)
    report = check(sim.snapshot(), hk, history=history)
    assert codes(report) == {"NOT_REGISTERED"}
    last_seen = max(s.block for s in history if s.by_hotkey(hk) is not None)
    assert report.findings[0].evidence["last_seen_block"] == last_seen
    assert last_seen < history[-1].block


def test_stale_validator():
    sim = SimulatedSubnet()
    hk = sim.make_stale(1, sim.start_block)
    sim.advance(3000)  # more than half the default activity cutoff
    report = check(sim.snapshot(), hk)
    assert report.role == "validator"
    assert {"WEIGHTS_STALE", "LOW_VTRUST"} <= codes(report)


def test_inactive_validator_past_cutoff():
    sim = SimulatedSubnet()
    hk = sim.make_stale(2, sim.start_block)
    sim.advance(6000)
    assert "WEIGHTS_INACTIVE" in codes(check(sim.snapshot(), hk))


def test_new_miner_immunity_warning():
    sim = SimulatedSubnet(immunity_period=7300)
    sim.advance(200)
    newest = [e for e in sim.events if e[1] == "registered"][-1][2]
    sim.advance(1000)
    report = check(sim.snapshot(), newest)
    assert "IMMUNITY_ENDING" in codes(report)
    assert "EVICTION_RISK" not in codes(report)


def test_eviction_warning_also_comes_from_the_expected_time():
    from neuron_doctor.health import EVICTION_WARN_HOURS

    sim = SimulatedSubnet(registrations_every=100, immunity_period=700)
    history = []
    for _ in range(40):
        sim.advance(100)
        history.append(sim.snapshot())
    snap = history[-1]
    from neuron_doctor.risk import eviction_order

    sixth = eviction_order(snap)[5]  # place 6: past the rank threshold of 3
    report = check(snap, sixth.hotkey, history=history)
    f = next(f for f in report.findings if f.code == "EVICTION_RISK")
    assert f.evidence["eta_hours"] <= EVICTION_WARN_HOURS
    assert "about" in f.title


def test_warning_before_immunity_ends_at_the_front_of_the_line():
    from neuron_doctor.risk import eviction_order

    sim = SimulatedSubnet(immunity_period=700, registrations_every=10_000)
    snap = sim.snapshot()
    me = next(n for n in snap.neurons if not n.validator_permit)
    me.block_at_registration = snap.block - 700 + 300  # 300 blocks (1 h) of immunity left
    me.emission_rao = min(n.emission_rao for n in eviction_order(snap)) - 1
    report = check(snap, me.hotkey)
    f = next(f for f in report.findings if f.code == "EVICTION_RISK")
    assert f.evidence["rank_when_immunity_ends"] == 1
    assert f.severity == "critical" and "Immunity ends" in f.title


def test_no_immunity_end_warning_for_a_well_earning_neuron():
    sim = SimulatedSubnet(immunity_period=700, registrations_every=10_000)
    snap = sim.snapshot()
    me = max((n for n in snap.neurons if not n.validator_permit), key=lambda n: n.emission_rao)
    me.block_at_registration = snap.block - 700 + 300
    assert "EVICTION_RISK" not in codes(check(snap, me.hotkey))
