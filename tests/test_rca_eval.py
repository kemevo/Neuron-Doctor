from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.rca_eval import evaluate, summarise
from neuron_doctor.store import Store


def _record(tmp_path, change):
    sim = SimulatedSubnet(seed=3, registrations_every=10**7, max_uids=24)
    path = tmp_path / "db.sqlite"
    with Store(path) as store:
        for i in range(260):
            if i == 200:
                change(sim)
            store.save(sim.snapshot())
            sim.advance(100)
    return path, sim


def test_a_miner_nobody_weights_any_more_is_validators_stopped(tmp_path):
    hk = {}
    path, sim = _record(tmp_path, lambda s: hk.setdefault("hk", s.make_dark(10, s.block)))
    with Store(path, read_only=True) as store:
        out = evaluate(store, sim.netuid)
    ev = [e for e in out["events"] if e["hotkey"] == hk["hk"]]
    assert len(ev) == 1  # one event per drop, not one per snapshot while it lasts
    assert ev[0]["reference"] == "validators_stopped"
    assert ev[0]["answer"] == "validators_stopped"
    assert out["summary"]["right_when_answered"] == 1.0


def test_a_lower_score_from_the_same_validators_is_share_fell(tmp_path):
    path, sim = _record(tmp_path, lambda s: s.set_quality(11, 0.2 * s._slots[11].quality))
    hk = sim.hotkey_of(11)
    with Store(path, read_only=True) as store:
        out = evaluate(store, sim.netuid)
    ev = [e for e in out["events"] if e["hotkey"] == hk]
    assert ev and ev[0]["reference"] == "share_fell"
    assert ev[0]["detail"]["stopped_share_of_lost_support"] == 0


def test_summary_counts_add_up():
    events = [
        {"answer": "share_fell", "reference": "share_fell", "top": "OUTPERFORMED",
         "detail": {}},
        {"answer": None, "reference": "share_fell", "top": None, "detail": {}},
        {"answer": "subnet", "reference": "validators_stopped",
         "top": "LOWEST_EMISSION_NOT_IMMUNE", "detail": {}},
    ]
    s = summarise(events)
    assert (s["events"], s["answered"], s["coverage"]) == (3, 2, 0.667)
    assert s["right_when_answered"] == 0.5 and s["right_of_all"] == 0.333
    assert s["majority_reference"] == "share_fell" and s["majority_baseline"] == 0.667
    assert s["confusion"]["share_fell"]["none"] == 1
    assert s["eviction_cause_listed_first"] == 0.333
