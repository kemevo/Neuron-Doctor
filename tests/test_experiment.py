"""The experimental collector stops itself: time up, main collector errors, rate limits."""

import json

from neuron_doctor.experiment import Guard
from neuron_doctor.store import Store


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def _main(tmp_path):
    db = tmp_path / "main.sqlite"
    Store(db).close()
    return db


def test_stops_when_time_is_up_and_a_restart_does_not_extend_it(tmp_path):
    clock, main = Clock(), _main(tmp_path)
    g = Guard(tmp_path / "state.json", str(main), days=7, clock=clock)
    assert g.check({13: "saved"}, {13: 0}) is None
    clock.t += 6 * 86400
    g = Guard(tmp_path / "state.json", str(main), days=7, clock=clock)  # restarted
    assert g.check({13: "saved"}, {13: 0}) is None
    clock.t += 86400
    assert g.check({13: "saved"}, {13: 0}).startswith("finished")
    again = Guard(tmp_path / "state.json", str(main), days=7, clock=clock)
    assert again.finished.startswith("finished")


def test_stops_on_a_main_collector_failure_after_the_start(tmp_path):
    clock, main = Clock(), _main(tmp_path)
    with Store(main) as st:
        st.record_run(13, clock.t - 100, False, None, "old failure, before the start")
    g = Guard(tmp_path / "state.json", str(main), days=7, clock=clock)
    assert g.check({13: "saved"}, {13: 0}) is None
    with Store(main) as st:
        st.record_run(32, clock.t + 5, False, None, "timeout")
    why = g.check({13: "saved"}, {13: 0})
    assert why == "main collector recorded 1 failed read(s)"
    assert json.loads((tmp_path / "state.json").read_text())["stopped_reason"] == why


def test_stops_on_rate_limits_and_repeated_failures(tmp_path):
    main = _main(tmp_path)
    g = Guard(tmp_path / "a.json", str(main), days=7, clock=Clock())
    assert "rate limited" in g.check({102: "error: HTTP 429 Too Many Requests"}, {102: 1})
    g = Guard(tmp_path / "b.json", str(main), days=7, clock=Clock())
    assert g.check({13: "error: timeout"}, {13: 2}) is None
    assert g.check({13: "error: timeout"}, {13: 3}) == "3 failed reads in a row"
