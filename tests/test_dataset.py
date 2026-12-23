from typer.testing import CliRunner

from neuron_doctor.cli import app
from neuron_doctor.dataset import export_dataset, open_dataset
from neuron_doctor.store import Store

runner = CliRunner()


def _sim(tmp_path, hours=30):
    db = tmp_path / "sim.sqlite"
    r = runner.invoke(app, ["simulate", "--out", str(db), "--hours", str(hours)])
    assert r.exit_code == 0, r.output
    return db


def test_export_keeps_only_the_window_and_round_trips_gzip(tmp_path):
    db = _sim(tmp_path)
    with Store(db) as store:
        blocks = store.blocks(99)
    start, end = blocks[3], blocks[10]
    out = tmp_path / "cut.sqlite.gz"
    n = export_dataset(db, out, [99], start, end, notes={"netuid": 99, "hotkey": "5x"})
    assert n == 8
    with open_dataset(out) as (store, notes):
        assert store.blocks(99) == blocks[3:11]
        assert notes == {"netuid": 99, "hotkey": "5x"}


def test_demo_tells_the_story_of_an_evicted_hotkey(tmp_path):
    db = _sim(tmp_path, hours=48)
    with Store(db) as store:
        snaps = list(store.iter_snapshots(99))
    from neuron_doctor.timeline import deregistrations

    gone = deregistrations(snaps)
    assert gone, "the simulator should evict someone"
    hotkey = gone[0].hotkey
    out = tmp_path / "demo.sqlite.gz"
    export_dataset(db, out, [99], notes={"netuid": 99, "hotkey": hotkey, "story": "Test"})
    r = runner.invoke(app, ["demo", "--dataset", str(out)])
    assert r.exit_code == 0, r.output
    assert "Incident timeline" in r.output and "deregistered" in r.output
    assert "NOT_REGISTERED" in r.output
