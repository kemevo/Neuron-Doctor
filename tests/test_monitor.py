from neuron_doctor.config import WatchTarget
from neuron_doctor.fake import SimulatedSubnet
from neuron_doctor.monitor import Monitor
from neuron_doctor.notify import LogNotifier, TelegramNotifier, _chunks
from neuron_doctor.store import Store


def test_monitor_alerts_once_for_a_dark_miner_and_includes_a_cause(tmp_path):
    sim = SimulatedSubnet(registrations_every=100_000, decay_blocks=300)
    hk = sim.hotkey_of(15)
    store = Store(tmp_path / "db.sqlite")
    notifier = LogNotifier()
    mon = Monitor(store, [WatchTarget(sim.netuid, hk, "my-miner")], notifier, daily_report=False)
    for i in range(20):
        if i == 8:
            sim.make_dark(15, sim.block)
        store.save(sim.snapshot())
        mon.poll()
        sim.advance(100)
    texts = "\n".join(notifier.sent)
    assert "my-miner" in texts
    assert texts.count("No validator is setting weight on this miner") == 1  # one per incident
    assert "likely cause" in texts


def test_restart_does_not_repeat_open_alerts(tmp_path):
    sim = SimulatedSubnet(registrations_every=100_000)
    hk = sim.make_dark(15, sim.start_block)
    store = Store(tmp_path / "db.sqlite")
    for _ in range(5):
        store.save(sim.snapshot())
        sim.advance(100)
    first = LogNotifier()
    m1 = Monitor(store, [WatchTarget(sim.netuid, hk)], first, daily_report=False)
    m1.prime()
    assert first.sent == []  # priming is silent
    store.save(sim.snapshot())
    m1.poll()
    assert first.sent == []  # alerts were already open before the restart


def test_daily_report(tmp_path):
    sim = SimulatedSubnet(registrations_every=100_000)
    store = Store(tmp_path / "db.sqlite")
    store.save(sim.snapshot())
    now = [0.0]
    notifier = LogNotifier()
    mon = Monitor(store, [WatchTarget(sim.netuid, sim.hotkey_of(20), "m")], notifier,
                  clock=lambda: now[0])
    mon.poll()
    now[0] = 90_000
    mon.poll()
    assert any("daily report" in t for t in notifier.sent)


class _Resp:
    def __init__(self, code):
        self.status_code = code


class _Client:
    def __init__(self, code=200):
        self.code = code
        self.posts = []

    def post(self, url, json):
        self.posts.append((url, json))
        return _Resp(self.code)


def test_telegram_notifier_posts_and_reports_failure(caplog):
    client = _Client()
    tg = TelegramNotifier("123:abc", "42", client=client)
    assert tg.send("hello") is True
    assert client.posts[0][1]["chat_id"] == "42"
    bad = TelegramNotifier("123:abc", "42", client=_Client(403))
    assert bad.send("x") is False
    assert "123:abc" not in caplog.text  # the token never reaches the log


def test_long_messages_are_split():
    parts = _chunks("line\n" * 2000, 4000)
    assert len(parts) == 3 and all(len(p) <= 4000 for p in parts)


def test_http_client_logs_cannot_leak_the_token():
    import logging

    import neuron_doctor.notify  # noqa: F401

    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpcore").getEffectiveLevel() >= logging.WARNING


def test_an_evicted_target_is_called_evicted_without_a_health_line(tmp_path):
    from neuron_doctor import service

    sim = SimulatedSubnet(registrations_every=200, immunity_period=300, decay_blocks=300)
    hk = sim.make_dark(15, sim.start_block)
    store = Store(tmp_path / "db.sqlite")
    notifier = LogNotifier()
    mon = Monitor(store, [WatchTarget(sim.netuid, hk, "my-miner")], notifier, daily_report=False)
    gone_at = None
    for _ in range(200):
        store.save(sim.snapshot())
        mon.poll()
        if gone_at is None and sim.snapshot().by_hotkey(hk) is None:
            gone_at = sim.block
        sim.advance(100)
        if gone_at and sim.block > gone_at + 300:
            break
    assert gone_at, "the dark miner should have been evicted"
    msg = next(m for m in notifier.sent if "NOT_REGISTERED" in m)
    assert "Evicted: last seen registered at block" in msg
    assert "operational health" not in msg and "eviction risk none" not in msg
    d = service.diagnosis(store, sim.netuid, hk)
    assert d["registered"] is False and d["eviction_risk"]["level"] == "evicted"
    assert d["headline"].startswith("Evicted:")
    # The diagnosis names the exact last snapshot it was seen in, not a sampled one.
    with Store(tmp_path / "db.sqlite") as st:
        blocks = st.blocks(sim.netuid)
        seen = max(b for b in blocks if st.load(sim.netuid, b).by_hotkey(hk) is not None)
        nxt = min(b for b in blocks if b > seen)
    assert d["headline"] == f"Evicted: last seen registered at block {seen}, gone by block {nxt}"
    # The alert and the daily report give the same block range (the daily report
    # used to give the sampled blocks, up to ~600 blocks wider).
    exact = f"last seen registered at block {seen}, gone by block {nxt}"
    assert exact in msg
    assert exact in mon.daily_report()


def test_preliminary_warnings_reach_telegram_only_when_asked(tmp_path):
    from neuron_doctor.alerts import AlertEngine

    def run(preliminary):
        # A slow fade, so the miner passes through the warning zone before critical.
        sim = SimulatedSubnet(registrations_every=150, immunity_period=300, decay_blocks=2000)
        hk = sim.make_dark(15, sim.start_block)
        store = Store(tmp_path / f"db-{preliminary}.sqlite")
        notifier = LogNotifier()
        mon = Monitor(store, [WatchTarget(sim.netuid, hk, "my-miner")], notifier,
                      engine=AlertEngine(preliminary=preliminary), daily_report=False)
        for _ in range(120):
            store.save(sim.snapshot())
            mon.poll()
            sim.advance(100)
        return notifier.sent

    off, on = run(False), run(True)
    assert not any("early warning" in m for m in off)
    early = [m for m in on if "early warning, not confirmed yet" in m]
    assert early and "confirms it or clears it" in early[0]
    # Everything else is the same: the preliminary tier only adds messages.
    assert [m for m in on if m not in early] == off
