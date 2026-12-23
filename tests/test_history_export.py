import io

from neuron_doctor.config import WatchTarget
from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.history_export import collect_samples, write_openmetrics
from neuron_doctor.store import Store


def test_openmetrics_export_is_ordered_and_timestamped(tmp_path):
    sim = SimulatedSubnet(registrations_every=100_000)
    store = Store(tmp_path / "db.sqlite")
    times = []
    for _ in range(4):
        snap = sim.snapshot()
        times.append(snap.collected_at)
        store.save(snap)
        sim.advance(100)
    target = WatchTarget(sim.netuid, sim.hotkey_of(20), "m20")
    samples = collect_samples(store, [sim.netuid], [target], until=times[3])
    buf = io.StringIO()
    n = write_openmetrics(samples, buf)
    text = buf.getvalue()
    assert text.endswith("# EOF\n")
    assert n > 0
    lines = [ln for ln in text.splitlines() if ln.startswith("neuron_doctor_subnet_uids")]
    assert len(lines) == 3  # the 4th snapshot is excluded by `until`
    stamps = [float(ln.rsplit(" ", 1)[1]) for ln in lines]
    assert stamps == sorted(stamps) == [round(t, 3) for t in times[:3]]
    assert 'neuron_doctor_health_score{hotkey="' in text and 'label="m20"' in text
