import json
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from neuron_doctor.fake import SimulatedSubnet  # noqa: E402
from neuron_doctor.risk import eviction_order  # noqa: E402
from neuron_doctor.store import Store  # noqa: E402
from neuron_doctor.web.api import create_app  # noqa: E402


@pytest.fixture
def client(tmp_path):
    sim = SimulatedSubnet(seed=9, registrations_every=300)
    sim.start_time = time.time() - 39 * 100 * 12  # the last snapshot is "now": fresh data
    path = tmp_path / "db.sqlite"
    with Store(path) as store:
        for _ in range(40):
            store.save(sim.snapshot())
            sim.advance(100)
        snap = store.latest(sim.netuid)
    acc = tmp_path / "acc.json"
    acc.write_text(json.dumps({"totals": {"observed": 1}}))
    app = create_app(str(path), accuracy_path=str(acc), per_minute=1000)
    return TestClient(app), sim, snap


def test_pages_and_api(client):
    c, sim, snap = client
    hk = eviction_order(snap)[0].hotkey
    assert c.get("/").status_code == 200 and "Neuron Doctor" in c.get("/").text
    assert c.get("/static/app.js").status_code == 200
    assert c.get("/api/subnets").json()[0]["netuid"] == sim.netuid
    assert c.get(f"/api/find/{hk}").json()[0]["netuid"] == sim.netuid
    d = c.get(f"/api/diagnosis/{sim.netuid}/{hk}").json()
    assert d["registered"] and d["data"]["block"] == snap.block
    assert c.get(f"/api/survival/{sim.netuid}/{hk}?change=20").status_code == 200
    assert c.get(f"/api/xray/{sim.netuid}/{hk}").status_code == 200
    assert c.get(f"/api/line/{sim.netuid}").json()["line"][0]["hotkey"] == hk
    assert c.get("/api/accuracy").json()["totals"]["observed"] == 1
    assert c.get("/api/replay").status_code == 404  # none published in this test


def test_bad_input_is_refused_before_any_query(client):
    c, sim, _ = client
    assert c.get(f"/api/diagnosis/{sim.netuid}/not-a-key").status_code == 422
    assert c.get(f"/api/diagnosis/{sim.netuid}/' OR 1=1 --").status_code in (404, 422)
    assert c.get("/api/diagnosis/abc/x").status_code == 422
    hk = "5" * 47
    assert c.get(f"/api/survival/{sim.netuid}/{hk}?change=5000").status_code == 422


def test_security_headers_and_rate_limit(tmp_path):
    path = tmp_path / "db.sqlite"
    with Store(path) as store:
        store.save(SimulatedSubnet().snapshot())
    c = TestClient(create_app(str(path), per_minute=3))
    r = c.get("/api/subnets")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    codes = [c.get("/api/subnets").status_code for _ in range(4)]
    assert codes[-1] == 429


def test_web_opens_the_database_read_only(tmp_path):
    path = tmp_path / "db.sqlite"
    with Store(path) as store:
        store.save(SimulatedSubnet().snapshot())
    ro = Store(path, read_only=True)
    import sqlite3

    with pytest.raises(sqlite3.OperationalError):
        ro.save(SimulatedSubnet(seed=2).snapshot())


def test_examples_docs_redirect_and_csv(client, tmp_path):
    c, sim, snap = client
    ex = c.get("/api/examples").json()
    assert set(ex) == {"healthy", "at_risk", "critical"}
    for kind, pick in ex.items():
        if pick is None:
            continue
        assert snap.by_hotkey(pick["hotkey"]) is not None, kind
        d = c.get(f"/api/diagnosis/{pick['netuid']}/{pick['hotkey']}").json()
        assert d["score"] == pick["score"]
    crit = ex["critical"]
    if crit:
        assert crit["worst"] == "critical" and crit["rank"] <= 3
    if ex["healthy"]:
        assert ex["healthy"]["worst"] == "ok"
    page = c.get("/")
    assert page.status_code == 200 and "/static/app.js?v=" in page.text
    assert "/static/style.css?v=" in page.text and "/static/og.png" in page.text
    assert c.get("/static/og.png").status_code == 200
    r = c.get("/api/docs", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "/#/api"
    assert "/api/examples" in c.get("/api/openapi.json").json()["paths"]
    acc = tmp_path / "acc2.json"
    acc.write_text(json.dumps({"subnets": [{"netuid": 13, "blocks": [1, 2], "recall": 0.9,
                                            "incident_precision": 0.8,
                                            "eviction_incidents_judged": 10,
                                            "unnecessary_incidents": 2,
                                            "matched_by_hotkey": {"recall": 0.95},
                                            "deregistrations_excluded": {"seen_once": 2}}]}))
    app = create_app(str(tmp_path / "db.sqlite"), accuracy_path=str(acc), per_minute=1000)
    csv = TestClient(app).get("/api/accuracy.csv")
    assert csv.headers["content-type"].startswith("text/csv")
    lines = csv.text.strip().splitlines()
    assert lines[0].startswith("netuid,") and lines[1].startswith("13,")
    assert "seen_once=2" in lines[1]
    row = dict(zip(lines[0].split(","), lines[1].split(","), strict=True))
    assert row["incident_precision"] == "0.8" and row["eviction_incidents_judged"] == "10"
    assert row["unnecessary_incidents"] == "2" and row["recall_matched_by_hotkey"] == "0.95"


def test_eviction_risk_is_shown_apart_from_health_with_labelled_evidence(client):
    c, sim, snap = client
    hk = eviction_order(snap)[0].hotkey
    d = c.get(f"/api/diagnosis/{sim.netuid}/{hk}").json()
    risk = d["eviction_risk"]
    assert risk["rank"] == 1 and risk["level"] in ("critical", "warn", "watch")
    assert d["operational_score"] >= d["score"]
    if risk["level"] in ("critical", "warn"):
        assert d["actions"][0]["kind"] == "eviction"
        assert "number 1 of" in d["actions"][0]["text"]
    for cause in d["causes"]:
        for e in cause["evidence"]:
            if e["reference"] is not None:
                assert e["reference_kind"]
            if e["what"] == "eviction rank":
                assert e["reference_kind"] == "warning threshold"


def test_freshness_is_judged_per_subnet(client, tmp_path):
    from neuron_doctor import service

    c, sim, snap = client
    h = c.get("/api/health").json()
    assert h["api"] == "ok" and h["data"] == "operational" and h["subnets_fresh"] == 1
    assert h["per_subnet"][0]["coverage_24h"] > 0
    assert any(c.get("/api/examples").json().values())  # fresh data gives live examples
    # Old data: never shown as a live example, and flagged on every answer.
    old = SimulatedSubnet(seed=9, registrations_every=300)
    path = tmp_path / "old.sqlite"
    with Store(path) as store:
        for _ in range(5):
            store.save(old.snapshot())
            old.advance(100)
    stale = TestClient(create_app(str(path), per_minute=1000))
    assert stale.get("/api/health").json()["data"] == "offline"
    assert not any(stale.get("/api/examples").json().values())
    hk = old.snapshot().neurons[5].hotkey
    assert stale.get(f"/api/diagnosis/{old.netuid}/{hk}").json()["data"]["stale"] is True
    # The overall status from a mix of subnets.
    s = lambda *xs: [{"status": x} for x in xs]  # noqa: E731
    assert service.overall_status(s("fresh", "fresh")) == "operational"
    assert service.overall_status(s("fresh", "delayed")) == "delayed"
    assert service.overall_status(s("fresh", "stale")) == "degraded"
    assert service.overall_status(s("stale", "stale")) == "offline"
    assert service.overall_status([]) == "unknown"
    assert service.data_status(30, 20) == "fresh" and service.data_status(90, 20) == "delayed"
    assert service.data_status(200, 20) == "stale"


def test_lookup_and_coldkey_portfolio(client):
    c, sim, snap = client
    miner = next(n for n in snap.neurons if not n.validator_permit)
    ck = miner.coldkey
    owned = [n for n in snap.neurons if n.coldkey == ck]
    look = c.get(f"/api/lookup/{ck}").json()
    assert look["kind"] in ("coldkey", "both") and len(look["as_coldkey"]) == len(owned)
    assert c.get(f"/api/lookup/{miner.hotkey}").json()["as_hotkey"][0]["uid"] == miner.uid
    p = c.get(f"/api/portfolio/{ck}").json()
    assert p["summary"]["neurons"] == len(owned) and p["subnets_searched"] == [sim.netuid]
    order = {"critical": 0, "warn": 1, "watch": 2, "low": 3, "immune": 4, "none": 5}
    levels = [order[r["eviction_risk"]] for r in p["neurons"]]
    assert levels == sorted(levels)  # most at risk first
    for r in p["neurons"]:
        d = c.get(f"/api/diagnosis/{r['netuid']}/{r['hotkey']}").json()
        assert d["operational_score"] == r["operational_score"]
        assert d["eviction_risk"]["level"] == r["eviction_risk"]
    csv = c.get(f"/api/portfolio/{ck}.csv")
    assert csv.headers["content-type"].startswith("text/csv")
    assert len(csv.text.strip().splitlines()) == len(owned) + 1
    assert c.get("/api/lookup/not-an-address").status_code == 422


def test_subnet_neurons_and_rule_changes(client, tmp_path):
    import copy

    from neuron_doctor import params

    c, sim, snap = client
    t = c.get(f"/api/subnet/{sim.netuid}/neurons").json()
    assert len(t["neurons"]) == len(snap.neurons)
    hk = t["neurons"][0]["hotkey"]
    d = c.get(f"/api/diagnosis/{sim.netuid}/{hk}").json()
    assert d["eviction_risk"]["level"] == t["neurons"][0]["eviction_risk"]
    ch = c.get(f"/api/subnet/{sim.netuid}/changes").json()
    assert ch["changes"] == [] and ch["checked"]["snapshots"] > 1
    # A shorter immunity is found, with how many neurons it exposes; a missing value is not.
    a, b = copy.deepcopy(snap), copy.deepcopy(snap)
    b.block += 100
    b.immunity_period = a.immunity_period // 4
    found = params.diff(a, b)
    assert [x.key for x in found] == ["immunity_period"] and found[0].neurons_affected is not None
    b.hyperparams = {k: v for k, v in (b.hyperparams or {}).items() if k != "tempo"}
    assert "tempo" not in [x.key for x in params.diff(a, b)]


def test_versioned_paths_and_evidence_types(client):
    c, sim, snap = client
    r = c.get("/api/v1/health")
    assert r.status_code == 200 and r.headers["X-API-Version"] == "1"
    assert r.json()["data"] == c.get("/api/health").json()["data"]
    hk = eviction_order(snap)[0].hotkey
    d = c.get(f"/api/v1/diagnosis/{sim.netuid}/{hk}").json()
    types = {e["evidence_type"] for cause in d["causes"] for e in cause["evidence"]}
    assert types and types <= {"on-chain", "calculated", "estimated"}


def test_subnets_say_whether_the_accuracy_report_covers_them(client):
    c, sim, _ = client
    s = c.get("/api/subnets").json()[0]
    assert s["accuracy_measured"] is False  # the fixture's report has no subnets
    assert s["recorded_since"] is not None


def test_rca_accuracy_is_served_without_the_event_list(client, tmp_path):
    c, _, _ = client
    empty = c.get("/api/rca-accuracy")
    assert empty.status_code == 200 and empty.json()["available"] is False
    (tmp_path / "rca-accuracy.json").write_text(json.dumps(
        {"totals": {"events": 2}, "subnets": [{"netuid": 1, "events_list": [{"x": 1}]}]}))
    r = c.get("/api/rca-accuracy").json()
    assert r["totals"]["events"] == 2 and "events_list" not in r["subnets"][0]


def test_explore_gives_an_example_for_each_feature(client):
    c, sim, snap = client
    ex = c.get("/api/explore").json()
    for key in ("healthy", "at_risk", "critical", "validator_stopped", "evicted", "coldkey",
                "early_warning", "measured_subnets"):
        assert key in ex
    assert ex["coldkey"] is None or ex["coldkey"]["hotkeys_here"] >= 2
    if ex["evicted"]:
        assert ex["evicted"]["last_block"] < snap.block
    assert c.get("/#/explore").status_code == 200


def test_front_end_never_appends_null_as_text():
    """Native Element.append turns null into the text "null"; the app's own append()
    helper skips it. Every view must use the helper."""
    import re
    from pathlib import Path

    js = (Path(__file__).parent.parent / "src/neuron_doctor/web/static/app.js").read_text()
    native = [m.group(0) for m in re.finditer(r"\b(\w+)\.append\(", js)
              if m.group(1) != "parent"]
    assert native == []


def test_examples_are_served_stale_while_a_new_pick_runs(client, monkeypatch):
    from neuron_doctor import service

    c, _, _ = client
    first = c.get("/api/explore").json()
    calls = []
    real = service.explore

    def slow(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(service, "explore", slow)
    t0 = time.time()
    monkeypatch.setattr(time, "time", lambda: t0 + 3600)  # the cached pick is an hour old
    again = c.get("/api/explore").json()
    assert again == first  # answered at once from the old pick
    for _ in range(100):
        if calls:
            break
        time.sleep(0.01)
    assert calls  # a fresh pick was started in the background


def test_cache_policy_per_kind_of_answer():
    from neuron_doctor.web.api import cache_policy

    assert cache_policy("/api/diagnosis/13/x") == "no-store"
    assert cache_policy("/api/v1/portfolio/x") == "no-store"
    assert cache_policy("/api/health") == "no-store"
    assert cache_policy("/api/prospective") == "no-store"
    assert "s-maxage=180" in cache_policy("/api/explore")
    assert "s-maxage=86400" in cache_policy("/api/replay")
    assert "immutable" in cache_policy("/static/app.js", "v=abc")
    assert cache_policy("/static/app.js") == "no-cache"
    assert cache_policy("/") == "no-cache"


def test_answers_carry_server_timing_and_cache_headers(client):
    c, _, _ = client
    r = c.get("/api/health")
    assert r.headers["server-timing"].startswith("app;dur=")
    assert r.headers["cache-control"] == "no-store"
    e = c.get("/api/explore")
    assert "max-age=60" in e.headers["cache-control"]
    assert e.json()["picked_at"] > 0


def test_xray_can_be_pinned_to_a_block(client):
    c, sim, snap = client
    hk = snap.neurons[0].hotkey
    pinned = c.get(f"/api/xray/{sim.netuid}/{hk}", params={"block": snap.block - 500}).json()
    assert pinned["pinned_block"] == snap.block - 500
    assert pinned["block"] <= snap.block - 500


GONE = "5" + "Gone" * 12


def test_explore_drops_live_examples_that_left_their_subnet(tmp_path):
    from neuron_doctor import service

    sim = SimulatedSubnet(seed=9)
    with Store(tmp_path / "db.sqlite") as store:
        store.save(sim.snapshot())
        snap = store.latest(sim.netuid)
        picks = {"critical": {"netuid": sim.netuid, "hotkey": GONE},
                 "healthy": {"netuid": sim.netuid, "hotkey": snap.neurons[0].hotkey},
                 "evicted": {"netuid": sim.netuid, "hotkey": GONE}}
        out = service.drop_gone_examples(store, picks)
    assert out["critical"] is None and out["dropped"] == ["critical"]
    assert out["healthy"] is not None
    assert out["evicted"] is not None  # describes the past, stays


def test_tour_cases_and_pinned_simulator(client):
    c, sim, snap = client
    t = c.get("/api/tour")
    assert t.status_code == 200 and t.json()["recorded"] is True
    assert {"evicted", "simulator", "validator_loss"} <= set(t.json()["cases"])
    assert "max-age=3600" in t.headers["cache-control"]
    hk = eviction_order(snap)[0].hotkey
    s = c.get(f"/api/survival/{sim.netuid}/{hk}",
              params={"block": snap.block - 500, "change": 25}).json()
    assert s["pinned_block"] <= snap.block - 500
    assert any(x["emission_change_pct"] == 25 for x in s["scenarios"])


def test_tour_targets_exist_in_the_views():
    """Every element the guided tour highlights is marked in a real view."""
    import re
    from pathlib import Path

    js = (Path(__file__).parent.parent / "src/neuron_doctor/web/static/app.js").read_text()
    wanted = set(re.findall(r"\[data-tour=\"([\w-]+)\"\]", js))
    marked = set(re.findall(r"\"data-tour\": \"([\w-]+)\"", js))
    assert wanted == {"verdict", "causes", "xray", "sim", "replay", "acc-replay",
                      "acc-prospective", "ask"}
    assert wanted <= marked
    assert "TOUR_SECONDS = [10, 10, 10, 10, 15, 10, 10]" in js  # 75 seconds of reading
    assert "localStorage" not in js[js.index("TOUR_SECONDS ="):js.index("function route()")]


def test_pinned_views_cache_briefly():
    from neuron_doctor.web.api import cache_policy
    assert cache_policy("/api/diagnosis/102/HK", "block=9783418") == "public, max-age=300"
    assert cache_policy("/api/xray/102/HK", "block=1") == "public, max-age=300"
    assert cache_policy("/api/diagnosis/102/HK", "") == "no-store"
    assert cache_policy("/api/health", "block=1") == "no-store"


def test_home_examples_rank_like_the_diagnosis(tmp_path):
    """The home page's examples and the diagnosis of the same block give the same
    place in line out of the same number of candidates (validators included)."""
    from neuron_doctor import service

    sim = SimulatedSubnet(seed=9, registrations_every=300)
    sim.start_time = time.time() - 39 * 100 * 12
    with Store(tmp_path / "db.sqlite") as store:
        for _ in range(40):
            store.save(sim.snapshot())
            sim.advance(100)
        snap = store.latest(sim.netuid)
        assert any(n.validator_permit for n in eviction_order(snap))  # the case that differed
        picks = [p for p in service.examples(store).values() if p]
        assert picks
        for p in picks:
            d = service.diagnosis(store, p["netuid"], p["hotkey"])
            assert (p["rank"], p["candidates"]) == (
                d["eviction_risk"]["rank"], d["eviction_risk"]["candidates"]), p
            assert p["candidates"] == len(eviction_order(snap))


def test_examples_are_picked_again_when_a_new_snapshot_arrives(client, tmp_path, monkeypatch):
    from neuron_doctor import service

    c, sim, _ = client
    c.get("/api/examples")
    calls = []
    real = service.examples

    def counted(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(service, "examples", counted)
    c.get("/api/examples")
    time.sleep(0.05)
    assert not calls  # nothing new: the cached pick is reused
    sim.advance(100)
    with Store(tmp_path / "db.sqlite") as store:
        store.save(sim.snapshot())
    c.get("/api/examples")
    for _ in range(200):
        if calls:
            break
        time.sleep(0.01)
    assert calls  # a new snapshot starts a fresh pick, without waiting 10 minutes


def test_chain_verification_endpoint(client, tmp_path):
    c, _, _ = client
    assert c.get("/api/chain-verification").json()["available"] is False
    (tmp_path / "chain-verification.json").write_text(json.dumps({"observed": {"totals": {}}}))
    assert c.get("/api/chain-verification").json()["available"] is True
