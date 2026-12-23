"""A warning belongs to one registration of a hotkey, not to the hotkey forever."""

import copy

from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.replay import replay


def _snap(template, block, edits):
    """A copy of ``template`` at ``block`` with {uid: (hotkey, reg_block, emission)} applied."""
    s = copy.copy(template)
    s.block = block
    s.collected_at = template.collected_at + (block - template.block) * 12
    s.neurons = [copy.copy(n) for n in template.neurons]
    for n in s.neurons:
        n.block_at_registration = min(n.block_at_registration, block - 5000)
        if n.uid in edits:
            n.hotkey, n.block_at_registration, n.emission_rao = edits[n.uid]
    return s


def _story():
    sim = SimulatedSubnet(seed=3, registrations_every=10**9, immunity_period=200)
    t = sim.snapshot()
    hk, a, b = "5Target", 20, 21
    top = max(n.emission_rao for n in t.neurons) * 10
    reg2 = t.block + 250
    snaps = []
    # Life 1: lowest emission, past immunity -> a critical eviction warning.
    for i in range(3):
        snaps.append(_snap(t, t.block + 100 * i, {a: (hk, t.block - 9000, 0)}))
    # Evicted from uid a; the same hotkey registers again on uid b and earns a lot.
    for i in range(3, 9):
        snaps.append(_snap(t, t.block + 100 * i,
                           {a: ("5Newcomer", t.block + 250, top), b: (hk, reg2, top)}))
    # Life 2 ends without any warning: uid b now has another hotkey.
    for i in range(9, 12):
        snaps.append(_snap(t, t.block + 100 * i,
                           {a: ("5Newcomer", t.block + 250, top),
                            b: ("5Other", t.block + 850, top)}))
    return hk, snaps


def test_a_warning_from_an_earlier_registration_does_not_count():
    hk, snaps = _story()
    res = replay(snaps, hotkeys={hk})
    s = res.summary()
    assert s["deregistrations_evaluated"] == 2
    assert s["warned_before_deregistration"] == 1  # only the first life was warned
    # Matched by hotkey alone, the old rule would have counted both.
    assert s["matched_by_hotkey"]["warned_before_deregistration"] == 2


def test_a_new_registration_on_the_same_uid_is_an_eviction():
    sim = SimulatedSubnet(seed=3, registrations_every=10**9, immunity_period=200)
    t = sim.snapshot()
    hk, a = "5Target", 20
    snaps = [_snap(t, t.block + 100 * i, {a: (hk, t.block - 9000, 0)}) for i in range(3)]
    snaps += [_snap(t, t.block + 100 * i, {a: (hk, t.block + 250, 0)}) for i in range(3, 5)]
    s = replay(snaps, hotkeys={hk}).summary()
    assert s["deregistrations_observed"] == 1
    assert s["warned_before_deregistration"] == 1


def test_timeline_follows_every_registration():
    from neuron_doctor.timeline import build_timeline

    hk, snaps = _story()
    kinds = [e.kind for e in build_timeline(snaps, hk)]
    assert kinds.count("registered") == 1
    assert kinds.count("registered_again") == 1
    assert kinds.count("deregistered") == 2
    assert kinds.index("registered_again") > kinds.index("deregistered")
    # The second registration gets its own immunity, so its end is reported again.
    assert kinds.count("immunity_ended") == 2
    # Nothing from the first life is reported as "left" when the hotkey comes back.
    assert "left_eviction_zone" not in kinds


def test_a_rule_change_is_a_cause_and_a_notice(tmp_path):
    from neuron_doctor.monitor import Monitor
    from neuron_doctor.notify import Notifier
    from neuron_doctor.rca import diagnose
    from neuron_doctor.store import Store

    sim = SimulatedSubnet(seed=3, registrations_every=300, immunity_period=2000)
    snaps = []
    for _ in range(6):
        snaps.append(sim.snapshot())
        sim.advance(100)
    last = copy.deepcopy(snaps[-1])
    last.immunity_period = 500
    hk = last.neurons[25].hotkey
    d = diagnose(last, hk, snaps[:-1])
    assert "SUBNET_RULES_CHANGED" in [c.code for c in d.causes]

    class Sink(Notifier):
        def __init__(self):
            self.sent = []

        def send(self, text):
            self.sent.append(text)
            return True

    with Store(tmp_path / "db.sqlite") as store:
        for s in snaps[:-1] + [last]:
            store.save(s)
        sink = Sink()
        m = Monitor(store, [], sink, daily_report=False)
        m._evaluate(sim.netuid, [], snaps[-2].block, send=False)
        alerts = m._rule_changes(store.load(sim.netuid, last.block), [])
    assert alerts and alerts[0].kind == "rules_changed"
    assert "immunity_period" in alerts[0].evidence
