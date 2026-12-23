from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.risk import assess, eviction_order
from neuron_doctor.simulate import simulate


def _snap():
    sim = SimulatedSubnet(seed=8, registrations_every=300)
    for _ in range(20):
        sim.advance(100)
    return sim.snapshot()


def test_no_change_matches_the_live_rank():
    snap = _snap()
    first = eviction_order(snap)[0]
    s = simulate(snap, first.hotkey, 24.0)
    base = s.scenarios[0]
    assert base.emission_change_pct == 0 and base.rank == assess(snap, first.hotkey).rank == 1
    assert base.eta_hours == 1.0  # rank 1 at one registration per hour


def test_more_emission_never_moves_a_neuron_forward():
    snap = _snap()
    s = simulate(snap, eviction_order(snap)[1].hotkey, 24.0)
    ranks = [x.rank for x in s.scenarios if x.rate_change_pct == 0]
    assert ranks == sorted(ranks)


def test_reaching_the_target_emission_puts_it_outside_the_first_n():
    from neuron_doctor.simulate import _rank, _with_emission

    snap = _snap()
    me = eviction_order(snap)[0]
    s = simulate(snap, me.hotkey, 24.0, safe_ranks=(5,))
    t = s.targets[0]
    assert t.emission_rao > me.emission_rao and t.change_pct > 0
    rank, _ = _rank(_with_emission(snap, me.uid, t.emission_rao), me.uid, ignore_immunity=False)
    assert rank > 5
    rank_less, _ = _rank(_with_emission(snap, me.uid, t.emission_rao - 2), me.uid,
                         ignore_immunity=False)
    assert rank_less <= 5


def test_double_registration_rate_halves_the_time():
    snap = _snap()
    s = simulate(snap, eviction_order(snap)[2].hotkey, 24.0)
    now = next(x for x in s.scenarios if x.rate_change_pct == 0 and x.emission_change_pct == 0)
    fast = next(x for x in s.scenarios if x.rate_change_pct == 100)
    assert abs(fast.eta_hours - now.eta_hours / 2) < 1e-9


def test_zero_emission_gets_an_absolute_target_not_a_percentage():
    snap = _snap()
    me = eviction_order(snap)[0]
    me.emission_rao = 0
    s = simulate(snap, me.hotkey, 24.0, safe_ranks=(3,))
    assert [x.emission_change_pct for x in s.scenarios if not x.rate_change_pct] == [0.0]
    t = s.targets[0]
    assert t.change_pct is None and t.emission_rao > 0 and not t.already
