import yaml

from neuron_doctor.config import parse_config
from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.risk import eviction_order
from neuron_doctor.suggest import suggest_targets, to_yaml


def test_suggest_picks_risk_mid_and_validator_and_round_trips():
    sim = SimulatedSubnet()
    sim.advance(2000)
    snap = sim.snapshot()
    targets = suggest_targets(snap)
    labels = [t.label for t in targets]
    assert labels == ["sn99-at-risk", "sn99-mid-miner", "sn99-top-validator"]
    assert targets[0].hotkey == eviction_order(snap)[0].hotkey
    assert snap.by_hotkey(targets[2].hotkey).validator_permit
    cfg = parse_config(yaml.safe_load(to_yaml(targets)))
    assert [w.hotkey for w in cfg.watch] == [t.hotkey for t in targets]
