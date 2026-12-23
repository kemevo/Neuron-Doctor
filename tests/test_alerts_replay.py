from neuron_doctor.alerts import AlertEngine
from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.health import CRITICAL, WARN, Finding, HealthReport
from neuron_doctor.replay import replay


def report(codes, block=1, severity=WARN):
    return HealthReport(
        1, "5hk", block, "miner", 0, [Finding(c, severity, c, {"block": block}) for c in codes], {}
    )


def test_needs_two_readings_to_open_and_two_to_close():
    eng = AlertEngine()
    assert eng.evaluate(report(["LOW_INCENTIVE"], 1), 0) == []
    opened = eng.evaluate(report(["LOW_INCENTIVE"], 2), 0)
    assert [a.kind for a in opened] == ["open"]
    assert eng.evaluate(report(["LOW_INCENTIVE"], 3), 0) == []  # no repeat while open
    assert eng.evaluate(report([], 4), 0) == []
    closed = eng.evaluate(report([], 5), 0)
    assert [a.kind for a in closed] == ["close"]


def test_single_blip_never_alerts():
    eng = AlertEngine()
    alerts = []
    for i, codes in enumerate([["ZERO_INCENTIVE"], [], ["ZERO_INCENTIVE"], []]):
        alerts += eng.evaluate(report(codes, i), 0)
    assert alerts == []


def test_escalation_is_reported_once():
    eng = AlertEngine()
    eng.evaluate(report(["EVICTION_RISK"], 1), 0)
    eng.evaluate(report(["EVICTION_RISK"], 2), 0)
    esc = eng.evaluate(report(["EVICTION_RISK"], 3, CRITICAL), 0)
    assert [a.kind for a in esc] == ["escalate"]
    assert eng.evaluate(report(["EVICTION_RISK"], 4, CRITICAL), 0) == []


def test_subnet_wide_codes_are_suppressed():
    eng = AlertEngine()
    for i in range(3):
        assert eng.evaluate(report(["NO_VALIDATOR_WEIGHTS"], i), 0, {"NO_VALIDATOR_WEIGHTS"}) == []


def _recorded(seed=7, steps=150, every=100):
    sim = SimulatedSubnet(
        seed=seed, registrations_every=300, immunity_period=1000, decay_blocks=1200
    )
    sim.make_dark(12, sim.start_block + 3000)
    sim.make_dark(20, sim.start_block + 6000)
    snaps = []
    for _ in range(steps):
        snaps.append(sim.snapshot())
        sim.advance(every)
    return sim, snaps


def test_replay_warns_before_dark_miners_are_evicted():
    _, snaps = _recorded()
    res = replay(snaps)
    s = res.summary()
    assert s["deregistrations_evaluated"] > 0
    assert res.recall is not None and res.recall >= 0.8
    assert s["median_lead_hours"] is not None and s["median_lead_hours"] > 0


def test_replay_is_reproducible():
    _, snaps = _recorded(steps=60)
    a, b = replay(snaps).summary(), replay(snaps).summary()
    assert a == b


def test_watching_one_hotkey():
    sim = SimulatedSubnet(registrations_every=300, immunity_period=1000, decay_blocks=1200)
    sim.advance(400)
    hk = sim.make_dark(15, sim.block + 300)
    snaps = []
    for _ in range(40):
        snaps.append(sim.snapshot())
        sim.advance(100)
    res = replay(snaps, hotkeys={hk})
    codes = {a.code for a in res.alerts if a.kind == "open"}
    assert {"EVICTION_RISK", "AXON_NOT_SERVED", "NOT_REGISTERED"} <= codes
    assert res.warned == 1


def test_deregistration_does_not_report_other_findings_as_resolved():
    eng = AlertEngine()
    eng.evaluate(report(["EVICTION_RISK", "AXON_NOT_SERVED"], 1), 0)
    eng.evaluate(report(["EVICTION_RISK", "AXON_NOT_SERVED"], 2), 0)
    gone = eng.evaluate(report(["NOT_REGISTERED"], 3, CRITICAL), 0)
    assert [(a.kind, a.code) for a in gone] == [("open", "NOT_REGISTERED")]
    later = eng.evaluate(report(["NOT_REGISTERED"], 4, CRITICAL), 0)
    later += eng.evaluate(report(["NOT_REGISTERED"], 5, CRITICAL), 0)
    assert later == []


def test_critical_eviction_risk_opens_on_the_first_reading():
    eng = AlertEngine()
    opened = eng.evaluate(report(["EVICTION_RISK"], 1, CRITICAL), 0)
    assert [(a.kind, a.code) for a in opened] == [("open", "EVICTION_RISK")]
    assert eng.evaluate(report(["EVICTION_RISK"], 2, WARN), 0) == []  # needs two to open


def test_eviction_close_message_says_where_the_hotkey_stands_now():
    eng = AlertEngine()
    eng.evaluate(report(["EVICTION_RISK"], 1, CRITICAL), 0)
    later = HealthReport(1, "5hk", 2, "miner", 0, [], {"eviction_rank": 12})
    eng.evaluate(later, 0)
    closed = eng.evaluate(HealthReport(1, "5hk", 3, "miner", 0, [], {"eviction_rank": 14}), 0)
    assert closed[0].title == "No longer close to eviction (now number 14 in line)"
