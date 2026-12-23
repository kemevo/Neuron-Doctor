import json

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
