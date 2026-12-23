from prometheus_client import generate_latest

from neuron_doctor.config import WatchTarget
from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.metrics import MetricsExporter
from neuron_doctor.store import Store


def test_metrics_reflect_the_latest_snapshot(tmp_path):
    sim = SimulatedSubnet()
    dark = sim.make_dark(12, sim.start_block)
    store = Store(tmp_path / "db.sqlite")
    for _ in range(2):  # stop before the first registration evicts it (block 5_000_100)
        store.save(sim.snapshot())
        sim.advance(40)
    exp = MetricsExporter(
        store, [WatchTarget(sim.netuid, dark, "dark"), WatchTarget(sim.netuid, sim.hotkey_of(20))],
        [sim.netuid],
    )
    exp.update()
    text = generate_latest(exp.registry).decode()
    labels = f'{{hotkey="{dark}",label="dark",netuid="99"}}'
    assert f"neuron_doctor_eviction_rank{labels} 1.0" in text
    assert f"neuron_doctor_health_score{labels} 0.0" in text
    assert "neuron_doctor_subnet_uids" in text
    assert "neuron_doctor_last_snapshot_block" in text


def test_metrics_with_empty_database(tmp_path):
    exp = MetricsExporter(Store(tmp_path / "db.sqlite"), [], [1])
    exp.update()  # nothing recorded yet: must not fail
    assert "neuron_doctor_updates_total 1.0" in generate_latest(exp.registry).decode()
