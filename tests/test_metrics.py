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


def test_eviction_line_findings_and_causes(tmp_path):
    sim = SimulatedSubnet(registrations_every=100_000)
    store = Store(tmp_path / "db.sqlite")
    hk = sim.hotkey_of(15)
    for i in range(12):
        if i == 6:
            sim.make_dark(15, sim.block)
        store.save(sim.snapshot())
        sim.advance(100)
    exp = MetricsExporter(store, [WatchTarget(sim.netuid, hk, "dark")], [sim.netuid])
    exp.update()
    text = generate_latest(exp.registry).decode()
    assert text.count("neuron_doctor_eviction_line{") == 10
    assert 'place="01"' in text
    assert 'neuron_doctor_finding{code="ZERO_INCENTIVE"' in text
    assert "neuron_doctor_cause{" in text
    exp.update()  # labels are cleared each cycle, not duplicated
    assert generate_latest(exp.registry).decode().count("neuron_doctor_eviction_line{") == 10
