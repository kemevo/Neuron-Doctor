import pytest

from neuron_doctor.config import ConfigError, load_config, parse_config

HOTKEY = "5" + "A" * 47


def test_defaults():
    cfg = parse_config({})
    assert cfg.network == "finney"
    assert cfg.collect.interval_blocks == 100
    assert cfg.all_netuids == []


def test_watch_netuids_are_collected_too():
    cfg = parse_config(
        {"collect": {"netuids": [3, 1]}, "watch": [{"netuid": 7, "hotkey": HOTKEY}]}
    )
    assert cfg.all_netuids == [1, 3, 7]
    assert cfg.watch[0].role == "auto"


@pytest.mark.parametrize(
    "data",
    [
        {"collect": {"interval_blocks": 1}},
        {"collect": {"netuids": "1"}},
        {"watch": [{"netuid": 1}]},
        {"watch": [{"netuid": 1, "hotkey": "not-a-key"}]},
        {"watch": [{"netuid": 1, "hotkey": HOTKEY, "role": "boss"}]},
        {"telegram": {"token": "123:abc"}},
    ],
)
def test_bad_configs_are_rejected(data):
    with pytest.raises(ConfigError):
        parse_config(data)


def test_token_comes_from_environment(monkeypatch):
    cfg = parse_config({"telegram": {"enabled": True}})
    monkeypatch.setenv("NEURON_DOCTOR_TELEGRAM_TOKEN", "t")
    assert cfg.telegram.token() == "t"


def test_example_config_parses():
    from pathlib import Path

    example = Path(__file__).resolve().parent.parent / "config.example.yaml"
    cfg = load_config(example)
    assert cfg.all_netuids


def test_metrics_config_and_dashboard_json_are_valid():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    cfg = load_config(root / "deploy" / "config.docker.yaml")
    assert cfg.metrics.enabled and cfg.metrics.port == 9108
    dash = json.loads((root / "deploy/grafana/dashboards/neuron-doctor.json").read_text())
    exprs = [t["expr"] for p in dash["panels"] for t in p.get("targets", [])]
    assert len(exprs) > 20
    assert all("neuron_doctor_" in e for e in exprs)
