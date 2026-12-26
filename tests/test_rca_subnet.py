"""Root cause version 2: the subnet-wide cause from total miner emission and the
miner's share, emission concentration as context, and the cases with no data."""

import copy

from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.rca import RCA_VERSION, diagnose, miner_pool
from neuron_doctor.rca_eval import grouped, verdict

ME = 10
M = 100e9  # miner pay per epoch, rao


def _snaps(now_inc, now_total=M, base_total=M, base_inc=None, now_validators=None,
           dividends=0.0):
    """Four baseline snapshots a day before, then the snapshot to diagnose."""
    template = SimulatedSubnet(registrations_every=10**7, n_validators=0).snapshot()
    n = len(template.neurons)
    base_inc = base_inc or {u: 1 / n for u in range(n)}

    def make(block, inc, total, validators):
        s = copy.copy(template)
        s.block = block
        s.neurons = [copy.copy(x) for x in template.neurons]
        for x in s.neurons:
            x.validator_permit = False
            x.block_at_registration = template.block - 100_000
            x.incentive = inc.get(x.uid, 0.0)
            x.dividends = dividends
            x.emission_rao = int(x.incentive * total)
            x.w_in_count = validators.get(x.uid, 5) if validators else 5
            x.w_in_share = x.incentive
        return s

    now = template.block + 20_000
    history = [make(now - 7200 - k * 600, base_inc, base_total, None) for k in range(4)]
    history.sort(key=lambda s: s.block)
    snap = make(now, now_inc, now_total, now_validators)
    return snap, history


def _codes(d):
    return [c.code for c in d.causes], [c.code for c in d.context]


def _uniform(override=None, n=32):
    inc = {u: 1.0 for u in range(n)}
    inc.update(override or {})
    s = sum(inc.values())
    return {u: v / s for u, v in inc.items()}


def test_whole_subnet_dropped_and_share_held():
    snap, hist = _snaps(_uniform(), now_total=M * 0.5)
    d = diagnose(snap, snap.by_uid(ME).hotkey, hist)
    causes, _ = _codes(d)
    assert "SUBNET_WIDE_DROP" in causes and "OUTPERFORMED" not in causes
    assert round(d.subnet_change_pct) == -50 and d.rca_version == RCA_VERSION


def test_concentration_is_context_not_a_subnet_cause():
    inc = _uniform({0: 60.0, 1: 60.0, 2: 60.0})  # three miners take most of the pay
    snap, hist = _snaps(inc)
    d = diagnose(snap, snap.by_uid(ME).hotkey, hist)
    causes, context = _codes(d)
    assert "SUBNET_WIDE_DROP" not in causes and "SUBNET_DROP_AND_SHARE_FELL" not in causes
    assert "EMISSION_CONCENTRATED" in context
    assert d.subnet["top10_share"] > d.subnet["top10_share_before"] + 0.1


def test_relative_loss_with_the_same_validators_is_outperformed():
    snap, hist = _snaps(_uniform({ME: 0.4}))
    d = diagnose(snap, snap.by_uid(ME).hotkey, hist)
    causes, context = _codes(d)
    assert "OUTPERFORMED" in causes and "SUBNET_WIDE_DROP" not in causes
    assert "EMISSION_CONCENTRATED" not in context


def test_validator_support_lost():
    snap, hist = _snaps(_uniform({ME: 0.1}), now_validators={ME: 1})
    causes, _ = _codes(diagnose(snap, snap.by_uid(ME).hotkey, hist))
    assert "VALIDATORS_NOT_WEIGHTING" in causes and "SUBNET_WIDE_DROP" not in causes


def test_subnet_drop_and_own_share_fell_shows_both():
    snap, hist = _snaps(_uniform({ME: 0.4}), now_total=M * 0.5)
    causes, _ = _codes(diagnose(snap, snap.by_uid(ME).hotkey, hist))
    assert "SUBNET_DROP_AND_SHARE_FELL" in causes and "SUBNET_WIDE_DROP" not in causes
    assert "OUTPERFORMED" in causes  # the miner's own part is still looked at


def test_subnet_paying_no_miner_at_all():
    snap, hist = _snaps({u: 0.0 for u in range(32)})
    assert miner_pool(snap).total == 0
    d = diagnose(snap, snap.by_uid(ME).hotkey, hist)
    causes, _ = _codes(d)
    assert causes[0] == "SUBNET_WIDE_DROP" or "SUBNET_WIDE_DROP" in causes
    assert "no miner emission" in next(c for c in d.causes if c.code == "SUBNET_WIDE_DROP").title


def test_no_comparable_data_says_so():
    # every UID also earns dividends, so the miner pay per epoch cannot be read
    snap, hist = _snaps(_uniform({ME: 0.4}), dividends=0.01)
    assert miner_pool(snap).total is None
    causes, context = _codes(diagnose(snap, snap.by_uid(ME).hotkey, hist))
    assert "SUBNET_COMPARISON_UNAVAILABLE" in context
    assert "SUBNET_WIDE_DROP" not in causes and "SUBNET_DROP_AND_SHARE_FELL" not in causes


def test_mixed_and_subnet_verdicts_skip_snapshots_with_no_miner_pay():
    before = {"emission": 100.0, "validators": 10, "share": 0.01}
    later = [{"emission": 0, "validators": 10, "share": 0.0, "paid": 0} for _ in range(5)]
    assert verdict("subnet", before, later) == "cannot_tell"  # nothing paid: no share to judge
    paid = [{"emission": 50, "validators": 10, "share": 0.009, "paid": 30} for _ in range(4)]
    assert verdict("subnet", before, later + paid) == "holds"
    down = [{"emission": 40, "validators": 10, "share": 0.005, "paid": 30} for _ in range(4)]
    back = [{"emission": 90, "validators": 10, "share": 0.0098, "paid": 30} for _ in range(4)]
    assert verdict("mixed", before, down) == "holds"
    assert verdict("mixed", before, back) == "contradicted"


def test_moments_and_episodes_count_miners_that_fell_together_once():
    evs = [{"answer": "subnet", "verdict": "contradicted", "netuid": 32, "block": 1000}] * 185
    evs += [{"answer": "subnet", "verdict": "holds", "netuid": 13, "block": 2000},
            {"answer": "subnet", "verdict": "holds", "netuid": 13, "block": 2200}]
    g = grouped(evs)["subnet"]
    assert g["moment_count"] == 3 and g["episode_count"] == 2
    assert g["episodes"] == {"contradicted": 1, "holds": 1}


def test_rca_prospective_scores_only_new_drops_and_refuses_changed_rules(tmp_path, monkeypatch):
    import json

    from typer.testing import CliRunner

    from neuron_doctor import rca
    from neuron_doctor.cli import app
    from neuron_doctor.store import Store

    db = tmp_path / "db.sqlite"
    sim = SimulatedSubnet(registrations_every=10**7)
    with Store(db) as store:
        for _ in range(5):
            store.save(sim.snapshot())
            sim.advance(100)
    run = CliRunner()
    folder = tmp_path / "pro"

    def cmd(action):
        return run.invoke(app, ["rca-prospective", action, "--db", str(db), "--dir", str(folder)])

    assert cmd("start").exit_code == 0
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["rca_version"] == RCA_VERSION and manifest["start_blocks"]
    assert cmd("start").exit_code == 2  # never restarted
    assert cmd("score").exit_code == 0
    assert json.loads((folder / "score.json").read_text())["totals"]["events"] == 0
    monkeypatch.setattr(rca, "RCA_THRESHOLDS", {**rca.RCA_THRESHOLDS, "own_drop_pct": -10.0})
    assert cmd("score").exit_code == 3


def test_eviction_replay_does_not_depend_on_root_cause_analysis(monkeypatch):
    """The eviction recall and the frozen prospective test use check() and the alert
    engine only: replaying with root cause analysis broken gives the same result."""
    from neuron_doctor import rca
    from neuron_doctor.replay import replay

    sim = SimulatedSubnet(seed=4, registrations_every=300)
    snaps = []
    for _ in range(30):
        snaps.append(sim.snapshot())
        sim.advance(100)
    before = replay(snaps).summary()

    def broken(*a, **k):
        raise AssertionError("replay must not call root cause analysis")

    monkeypatch.setattr(rca, "diagnose", broken)
    assert replay(snaps).summary() == before


def test_owner_key_taking_all_miner_emission_is_subnet_wide():
    """Subnet 32 at block 9,763,316: the owner's own UID got all of the incentive."""
    snap, hist = _snaps({0: 1.0})
    owner = snap.by_uid(0)
    for s in [snap, *hist]:
        s.owner_coldkey, s.owner_hotkey = owner.coldkey, owner.hotkey
    pool = miner_pool(snap)
    assert pool.total == 0 and pool.owner_share == 1.0 and pool.paid == 0
    d = diagnose(snap, snap.by_uid(ME).hotkey, hist)
    causes, _ = _codes(d)
    assert causes[0] == "SUBNET_WIDE_DROP"
    assert "owner" in d.causes[0].title and "burns" in d.causes[0].explanation
    assert d.subnet["owner_share"] == 1.0


def test_owner_share_is_left_out_of_the_other_miners_pool():
    inc = _uniform({0: 31.0})  # the owner takes half; the other 31 split the rest
    snap, hist = _snaps(inc)
    owner = snap.by_uid(0)
    snap.owner_coldkey = owner.coldkey
    pool = miner_pool(snap)
    assert abs(pool.owner_share - 0.5) < 1e-9
    assert abs(pool.total - M * 0.5) < M * 1e-6
    assert abs(pool.share[ME] - 1 / 31) < 1e-9


def test_shadow_validator_identity_counts_and_never_changes_a_verdict():
    from neuron_doctor.rca_eval import _shadow

    def ev(answer, verdict, kept):
        return {"answer": answer, "verdict": verdict,
                "shadow_validators": {"before": 5, "kept_median": kept} if kept is not None
                else None}

    events = [ev("share_fell", "holds", 0.2), ev("share_fell", "holds", 0.9),
              ev("share_fell", "cannot_tell", 0.6), ev("validators_stopped", "holds", 0.1),
              ev("share_fell", "holds", None)]
    out = _shadow(events)
    assert out["share_fell"] == {"with_data": 3, "kept_80_or_more": 1, "kept_50_to_80": 1,
                                 "kept_under_50": 1, "confirmed_but_identity_disagrees": 1}
    assert out["validators_stopped"]["kept_under_50"] == 1
    assert out["validators_stopped"]["confirmed_but_identity_disagrees"] == 0
    # verdict() takes no identity input, so the shadow cannot move a verdict
    import inspect
    assert "kept" not in inspect.getsource(verdict)


def test_evaluate_records_the_shadow_from_stored_weights(tmp_path):
    from neuron_doctor import rca_eval
    from neuron_doctor.store import Store

    sim = SimulatedSubnet(seed=7, registrations_every=10**7)
    with Store(tmp_path / "db.sqlite") as store:
        for _ in range(60):
            store.save(sim.snapshot())
            sim.advance(100)
        r = rca_eval.evaluate(store, sim.netuid)
    assert all("shadow_validators" in e and "_sup0" not in e for e in r["events"])
