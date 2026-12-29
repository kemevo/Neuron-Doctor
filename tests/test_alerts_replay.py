import pytest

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
    # An escalation is a second alert but not a second incident.
    assert s["eviction_incidents_judged"] <= s["eviction_warnings_judged"]
    assert s["unnecessary_incidents"] <= s["unnecessary_warnings"]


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


def _immune_risk(block, left):
    f = Finding("EVICTION_RISK", CRITICAL, "Immunity ends soon",
                {"block": block, "immunity_blocks_left": left})
    return HealthReport(61, "5hk", block, "miner", 0, [f], {"immunity_blocks_left": left})


def test_eviction_close_for_an_immune_miner_is_not_called_now_immune():
    # 29 Dec: a miner warned about where it lands when immunity ends started earning;
    # the close said "now immune" though it had been immune all along.
    eng = AlertEngine()
    eng.evaluate(_immune_risk(1, 275), 0)
    still = {"immunity_blocks_left": 174, "rank_when_immunity_ends": 51,
             "candidates_when_immunity_ends": 240}
    eng.evaluate(HealthReport(61, "5hk", 2, "miner", 0, [], dict(still)), 0)
    still["immunity_blocks_left"] = 74
    closed = eng.evaluate(HealthReport(61, "5hk", 3, "miner", 0, [], still), 0)
    assert closed[0].title == ("No longer close to eviction when its immunity ends in "
                               "about 15 min (it would be number 51 of 240 in line)")
    assert "now immune" not in closed[0].title


def test_eviction_close_after_registering_again():
    eng = AlertEngine()
    eng.evaluate(report(["EVICTION_RISK"], 1, CRITICAL), 0)  # ranked, not immune
    fresh = {"immunity_blocks_left": 4800}
    eng.evaluate(HealthReport(1, "5hk", 2, "miner", 0, [], dict(fresh)), 0)
    closed = eng.evaluate(HealthReport(1, "5hk", 3, "miner", 0, [], fresh), 0)
    assert closed[0].title == ("No longer close to eviction (registered again, "
                               "immune for about 16.0 h)")


def test_subnet_notice_does_not_flap_near_the_line():
    from neuron_doctor.alerts import subnet_wide_fractions

    sim = SimulatedSubnet(seed=3)
    snap = sim.snapshot()
    miners = [n for n in snap.neurons if not n.validator_permit]

    def with_zero_share(share):
        k = round(share * len(miners))
        for i, n in enumerate(miners):
            n.incentive = 0.0 if i < k else 0.01
            n.w_in_count = 3
        return snap

    eng = AlertEngine()
    sent = []
    for share in [0.51, 0.49, 0.51, 0.45, 0.52, 0.30, 0.30, 0.30]:
        sent += eng.subnet_notice(with_zero_share(share), 0)
        assert subnet_wide_fractions(snap)["ZERO_INCENTIVE"] == pytest.approx(share, abs=0.02)
    assert [a.kind for a in sent] == ["subnet_wide", "close"]
    assert eng.subnet_problems(snap.netuid) == set()


def test_codes_dropping_out_one_by_one_send_no_new_notice():
    sim = SimulatedSubnet(seed=3)
    snap = sim.snapshot()
    miners = [n for n in snap.neurons if not n.validator_permit]
    for n in miners:
        n.incentive, n.w_in_count = 0.0, 0
    eng = AlertEngine()
    first = eng.subnet_notice(snap, 0)
    assert len(first) == 1 and "NO_VALIDATOR_WEIGHTS" in first[0].code
    for n in miners:
        n.w_in_count = 4
    assert eng.subnet_notice(snap, 0) == [] and eng.subnet_notice(snap, 0) == []
    assert eng.subnet_problems(snap.netuid) == {"ZERO_INCENTIVE", "LOW_INCENTIVE"}


def _immunity(left):
    from neuron_doctor.health import Finding

    return Finding("IMMUNITY_ENDING", "warn", "Immunity ends in less than a day",
                   {"blocks_left": left})


def test_immunity_running_out_closes_as_a_warning_with_the_place_in_line():
    from neuron_doctor.monitor import format_alert

    eng = AlertEngine()
    for b in (1, 2):
        eng.evaluate(HealthReport(102, "5hk", b, "miner", 3, [_immunity(100)], {}), 0)
    eng.evaluate(HealthReport(102, "5hk", 3, "miner", 3, [], {"immunity_blocks_left": 0}), 0)
    closed = eng.evaluate(HealthReport(102, "5hk", 4, "miner", 3, [], {
        "immunity_blocks_left": 0, "eviction_rank": 12, "eviction_candidates": 214,
        "eviction_eta_hours": 7.5}), 0)
    assert closed[0].kind == "close" and closed[0].severity == "warn"
    text = format_alert(closed[0], None)
    assert text.startswith("🟠") and "number 12 of 214 in line, about 7.5 h" in text


def test_immunity_that_no_longer_ends_soon_closes_as_good_news():
    eng = AlertEngine()
    for b in (1, 2):
        eng.evaluate(HealthReport(102, "5hk", b, "miner", 3, [_immunity(100)], {}), 0)
    eng.evaluate(HealthReport(102, "5hk", 3, "miner", 3, [], {"immunity_blocks_left": 9000}), 0)
    closed = eng.evaluate(
        HealthReport(102, "5hk", 4, "miner", 3, [], {"immunity_blocks_left": 9000}), 0)
    assert closed[0].severity == "info" and "no longer ends within a day" in closed[0].title


def test_a_deregistered_hotkey_gets_no_immunity_message():
    from neuron_doctor.health import Finding

    eng = AlertEngine()
    for b in (1, 2):
        eng.evaluate(HealthReport(102, "5hk", b, "miner", 3, [_immunity(100)], {}), 0)
    gone = Finding("NOT_REGISTERED", "critical", "Hotkey is not registered", {})
    out = eng.evaluate(HealthReport(102, "5hk", 3, "miner", None, [gone], {}), 0)
    assert all(a.code != "IMMUNITY_ENDING" for a in out)


def test_info_findings_never_alert():
    from neuron_doctor.health import INFO

    eng = AlertEngine()
    alerts = []
    for i in range(4):
        alerts += eng.evaluate(report(["NEW_MINER_NO_INCENTIVE_YET"], i, INFO), 0)
    assert alerts == []
