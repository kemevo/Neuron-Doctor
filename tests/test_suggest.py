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
    miners_in_line = [n for n in eviction_order(snap) if not n.validator_permit]
    assert targets[0].hotkey == miners_in_line[4].hotkey
    assert snap.by_hotkey(targets[2].hotkey).validator_permit
    cfg = parse_config(yaml.safe_load(to_yaml(targets)))
    assert [w.hotkey for w in cfg.watch] == [t.hotkey for t in targets]
