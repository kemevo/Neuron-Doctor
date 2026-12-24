from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.rca_eval import evaluate, summarise, verdict
from neuron_doctor.store import Store

BEFORE = {"emission": 100.0, "validators": 10, "share": 0.01}


def _later(n, emission, validators, share):
    return [{"emission": emission, "validators": validators, "share": share, "axon": True}
            for _ in range(n)]


def test_verdicts_use_only_what_came_after():
    assert verdict("subnet", BEFORE, _later(5, 50, 10, 0.009)) == "holds"
    assert verdict("subnet", BEFORE, _later(5, 50, 10, 0.004)) == "contradicted"
    assert verdict("validators_stopped", BEFORE, _later(5, 10, 2, 0.001)) == "holds"
    assert verdict("validators_stopped", BEFORE, _later(5, 95, 2, 0.01)) == "contradicted"
    assert verdict("share_fell", BEFORE, _later(5, 60, 10, 0.006)) == "holds"
    assert verdict("share_fell", BEFORE, _later(5, 60, 3, 0.006)) == "contradicted"
    assert verdict("share_fell", BEFORE, _later(2, 60, 10, 0.006)) == "cannot_tell"


def test_a_miner_nobody_weights_any_more_holds_up_later(tmp_path):
    sim = SimulatedSubnet(seed=3, registrations_every=10**7, max_uids=24)
    path = tmp_path / "db.sqlite"
    hk = None
    with Store(path) as store:
        for i in range(320):
            if i == 200:
                hk = sim.make_dark(10, sim.block)
            store.save(sim.snapshot())
            sim.advance(100)
    with Store(path, read_only=True) as store:
        out = evaluate(store, sim.netuid)
    ev = [e for e in out["events"] if e["hotkey"] == hk]
    assert len(ev) == 1  # one event per drop, not one per snapshot while it lasts
    assert ev[0]["answer"] == "validators_stopped"
    assert ev[0]["verdict"] == "holds"
    assert all(x["block"] > ev[0]["block"] for x in ev[0]["later"])  # never the same data


def test_events_still_in_their_window_are_not_scored(tmp_path):
    sim = SimulatedSubnet(seed=3, registrations_every=10**7, max_uids=24)
    path = tmp_path / "db.sqlite"
    with Store(path) as store:
        for i in range(205):
            if i == 200:
                sim.make_dark(10, sim.block)
            store.save(sim.snapshot())
            sim.advance(100)
    with Store(path, read_only=True) as store:
        out = evaluate(store, sim.netuid)
    assert out["pending"] >= 1 and not out["events"]


def test_summary_counts_add_up():
    events = [
        {"answer": "share_fell", "verdict": "holds", "top": "OUTPERFORMED"},
        {"answer": None, "verdict": None, "top": None},
        {"answer": "subnet", "verdict": "contradicted", "top": "LOWEST_EMISSION_NOT_IMMUNE"},
        {"answer": "subnet", "verdict": "cannot_tell", "top": "SUBNET_WIDE_DROP"},
    ]
    s = summarise(events)
    assert (s["events"], s["named"], s["no_cause_named"]) == (4, 3, 1)
    assert (s["holds"], s["contradicted"], s["cannot_tell"]) == (1, 1, 1)
    assert s["holds_of_checkable"] == 0.5
    assert s["per_cause"]["subnet"] == {"holds": 0, "contradicted": 1, "cannot_tell": 1,
                                        "named": 2}
