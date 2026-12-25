import copy
import json

from neuron_doctor.audit import audit, is_hotkey_swap
from neuron_doctor.chain_verify import verify
from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.replay import replay
from neuron_doctor.store import Store


def _with_swap(n_snaps=12, at=8, uid=20):
    """Simulated snapshots where one UID's hotkey is swapped (same coldkey and
    registration block), as the chain's hotkey swap does."""
    sim = SimulatedSubnet(registrations_every=300)
    snaps = []
    for i in range(n_snaps):
        snap = sim.snapshot()
        if i >= at:
            snap = copy.copy(snap)
            snap.neurons = [copy.copy(n) for n in snap.neurons]
            snap.neurons[uid].hotkey = "5" + "S" * 47
        snaps.append(snap)
        sim.advance(100)
    return snaps


def test_a_hotkey_swap_is_not_an_eviction():
    snaps = _with_swap()
    old, new = snaps[7].neurons[20], snaps[8].neurons[20]
    assert is_hotkey_swap(old, new)
    s = audit(snaps).summary()
    assert s["hotkey_swaps"] == 1
    assert s["uid_changes"] == s["deregistrations"] + 1
    r = replay(snaps)
    assert r.hotkey_swaps == 1
    assert r.summary()["hotkey_swaps"] == 1


def test_verify_writes_three_separate_checks(tmp_path):
    with Store(tmp_path / "db.sqlite") as store:
        for snap in _with_swap():
            store.save(snap)
        out = verify(store)
    json.dumps(out)
    assert set(out) >= {"rule", "observed", "code"}
    t = out["observed"]["totals"]
    assert t["hotkey_swaps"] == 1 and t["unexplained"] == 0
    assert out["code"]["totals"]["full_snapshots"] == 12
    assert out["code"]["totals"]["line_differs"] == 0
    assert len(out["rule"]["reference"]["commit"]) == 40
