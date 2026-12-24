"""Shadow strategies: same readings, different rules; A must match the live replay."""

from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.replay import replay
from neuron_doctor.strategies import Reading, compare, events, record


def _snaps():
    sim = SimulatedSubnet(seed=7, registrations_every=300, immunity_period=1000,
                          decay_blocks=1200)
    for uid in (10, 12, 20, 25):
        sim.make_dark(uid, sim.start_block + 2000 * (uid - 9))
    out = []
    for _ in range(400):
        out.append(sim.snapshot())
        sim.advance(100)
    return out


def test_strategy_a_reproduces_the_replay():
    snaps = _snaps()
    res = replay(snaps)
    a = compare(record(snaps))["strategies"]["A"]
    assert a["evaluated"] == res.evaluated_deregistrations
    assert a["warned"] == res.warned
    assert a["judged_alerts"] == res.judged_warnings
    assert a["unnecessary_alerts"] == res.unnecessary_alerts
    assert a["judged_incidents"] == res.judged_incidents


def test_first_reading_strategies_warn_earlier_and_at_least_as_often():
    out = compare(record(_snaps()))
    s = out["strategies"]
    assert s["B"]["warned"] >= s["A"]["warned"]
    assert s["B"]["lead_minutes"]["median"] >= s["A"]["lead_minutes"]["median"]
    for k in ("D", "E"):  # between the two
        assert s["A"]["warned"] <= s[k]["warned"] <= s["B"]["warned"]
    # C: leads of B, Telegram load of A by default.
    assert s["C"]["warned"] == s["B"]["warned"]
    assert s["C"]["telegram_messages"] == s["A"]["telegram_messages"]
    assert s["C"]["telegram_messages_with_preliminary"] >= s["A"]["telegram_messages"]
    lc = out["late_causes"]
    assert lc["late"] + lc["missed"] == sum(lc["primary_cause"].values())


def test_state_machines():
    r = [Reading(100, None, 30, 9.0), Reading(200, "warn", 3, 1.8),
         Reading(300, "warn", 2, 1.2), Reading(400, "critical", 1, 0.4)]
    assert events("A", r) == [("open", 300), ("escalate", 400)]
    assert events("B", r) == [("open", 200), ("escalate", 400)]
    assert events("D", r) == [("open", 300), ("escalate", 400)]  # 1.8 h > 1.5 h
    assert events("E", r) == [("open", 200), ("escalate", 400)]  # 30 -> 3 places
    calm = [Reading(100, "warn", 3, 1.9), Reading(200, None, 9, 4.0),
            Reading(300, "warn", 3, 1.9), Reading(400, None, 9, 4.0), Reading(500, None, 9, 4.0)]
    assert events("A", calm) == []
    assert events("B", calm) == [("open", 100), ("close", 500)]  # the warn at 300 resets the count
