import json

from typer.testing import CliRunner

from neuron_doctor.cli import app
from neuron_doctor.store import Store

runner = CliRunner()


def test_simulate_check_timeline_replay(tmp_path):
    db = tmp_path / "sim.sqlite"
    r = runner.invoke(app, ["simulate", "--out", str(db), "--hours", "12"])
    assert r.exit_code == 0, r.output
    with Store(db) as store:
        snap = store.latest(99)
        hk = snap.by_uid(20).hotkey
    r = runner.invoke(app, ["check", "99", hk, "--db", str(db), "--json"])
    assert r.exit_code == 0, r.output
    assert "score" in json.loads(r.output)
    r = runner.invoke(app, ["timeline", "99", hk, "--db", str(db)])
    assert r.exit_code == 0 and "registered" in r.output
    r = runner.invoke(app, ["replay", "--db", str(db)])
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)[0]["netuid"] == 99


def test_check_without_data_fails_cleanly(tmp_path):
    r = runner.invoke(app, ["check", "1", "5x", "--db", str(tmp_path / "none.sqlite")])
    assert r.exit_code == 2
