"""FastAPI app. Every answer comes from recorded data through ``service``.

The database is opened read-only, inputs are validated before they reach a
query, nothing is fetched from the chain per request, and each client address
gets a small request budget so one visitor cannot hog the server.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from .. import analytics, service
from ..store import LineCache, Store

SS58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{46,48}$")
STATIC = Path(__file__).parent / "static"


class RateLimiter:
    def __init__(self, per_minute: int = 60):
        self.per_minute = per_minute
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and q[0] < now - 60:
                q.popleft()
            if len(q) >= self.per_minute:
                return False
            q.append(now)
            return True


def versioned(page: Path) -> str:
    """The page with ``?v=<content hash>`` on each local script and stylesheet.

    A CDN may keep static files in browsers for hours whatever the server says,
    so each deploy needs new file addresses for visitors to get the new code.
    """
    import hashlib

    html = page.read_text(encoding="utf-8")

    def stamp(match: re.Match) -> str:
        path = STATIC / match.group(2)
        if not path.is_file():
            return match.group(0)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:10]
        return f'{match.group(1)}/static/{match.group(2)}?v={digest}"'

    return re.sub(r'((?:src|href)=")/static/([\w./-]+\.(?:js|css|svg))"', stamp, html)


API_VERSION = "1"

# Cache-Control per kind of answer (see docs/performance.md). Live answers are
# never cached anywhere; slow-changing ones may be kept briefly by browsers and,
# if a cache rule is ever added for this host, by Cloudflare (s-maxage).
_CACHEABLE_API = {
    "/api/explore": "public, max-age=60, s-maxage=180, stale-while-revalidate=300",
    "/api/examples": "public, max-age=60, s-maxage=180, stale-while-revalidate=300",
    "/api/replay": "public, max-age=3600, s-maxage=86400",
    "/api/tour": "public, max-age=3600, s-maxage=86400",
    "/api/accuracy": "public, max-age=60, s-maxage=300",
    "/api/rca-accuracy": "public, max-age=60, s-maxage=300",
}


def cache_policy(path: str, query: str = "") -> str:
    if path.startswith("/api/v1/"):
        path = "/api/" + path[len("/api/v1/"):]
    if path.startswith("/api/"):
        # A view pinned to an earlier block reads recorded data only, so a short browser
        # cache is safe (the guided tour opens these); "now" views stay uncached.
        pinned = ("/api/diagnosis/", "/api/xray/", "/api/survival/")
        if "block=" in query and path.startswith(pinned):
            return "public, max-age=300"
        return _CACHEABLE_API.get(path, "no-store")
    if path.startswith("/static/") and "v=" in query:
        return "public, max-age=31536000, immutable"  # the address changes with the file
    if path.startswith("/static/"):
        return "public, max-age=604800" if path.endswith((".svg", ".png", ".ico")) else "no-cache"
    return "no-cache"  # the page itself: revalidate on every visit


def create_app(
    db_path: str,
    *,
    accuracy_path: str | None = None,
    replay_path: str | None = None,
    prospective_path: str | None = None,
    per_minute: int = 60,
    warm_examples: bool = False,
    ondemand=None,
):
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import (
        HTMLResponse,
        JSONResponse,
        PlainTextResponse,
        RedirectResponse,
    )
    from fastapi.staticfiles import StaticFiles

    app = FastAPI(title="Neuron Doctor", docs_url=None, redoc_url=None,
                  openapi_url="/api/openapi.json")
    limiter = RateLimiter(per_minute)
    local = threading.local()

    def store() -> Store:
        s = getattr(local, "store", None)
        if s is None:
            s = local.store = Store(db_path, read_only=True)
        return s

    subnet_list: list = [0.0, None]

    def subnets_now() -> list[dict]:
        """The subnet list (with each subnet's data age), at most 30 s old.

        Snapshots arrive every 20 minutes; this keeps /api/health and
        /api/subnets from re-reading every subnet on each request (about 45 ms of
        a half-CPU container, with spikes under load)."""
        if subnet_list[1] is None or time.time() - subnet_list[0] > 30:
            subnet_list[1] = service.subnets(store())
            subnet_list[0] = time.time()
        return subnet_list[1]

    def hotkey_ok(hotkey: str) -> str:
        if not SS58.match(hotkey):
            raise HTTPException(422, "not an SS58 hotkey address")
        return hotkey

    @app.middleware("http")
    async def versioned_paths(request: Request, call_next):
        # /api/v1/... is the same API as /api/...; the version is in every answer's header.
        if request.url.path.startswith("/api/v1/"):
            request.scope["path"] = "/api/" + request.url.path[len("/api/v1/"):]
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["X-API-Version"] = API_VERSION
        return response

    @app.middleware("http")
    async def guard(request: Request, call_next):
        started = time.perf_counter()
        if request.url.path.startswith("/api/") and request.url.path not in (
            "/api/docs", "/api/openapi.json", "/api/health"
        ):
            ip = request.headers.get("cf-connecting-ip") or (
                request.client.host if request.client else "?")
            if not limiter.allow(ip):
                return JSONResponse({"detail": "too many requests, try again in a minute"},
                                    status_code=429)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers.setdefault("Cache-Control", cache_policy(request.url.path,
                                                                   request.url.query))
        # How long this server took, so a slow answer can be split into app and network.
        response.headers["Server-Timing"] = f"app;dur={(time.perf_counter() - started) * 1000:.1f}"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        return response

    def answer(out: dict[str, Any]) -> dict[str, Any]:
        if "error" in out:
            raise HTTPException(404, out["error"])
        return out

    @app.get("/api/health")
    def health() -> dict:
        """The API is up; how fresh the recorded data is, per subnet and overall.

        ``api`` is about this service answering; ``data`` is about the collector:
        operational (every subnet fresh), delayed, degraded (some subnet stale),
        offline (every subnet stale) or unknown (no data)."""
        subs = subnets_now()
        data = service.overall_status(subs)
        count = {k: sum(1 for s in subs if s["status"] == k) for k in ("fresh", "delayed", "stale")}
        return {"api": "ok", "api_version": API_VERSION, "data": data,
                "ok": data in ("operational", "delayed"),
                "subnets": len(subs), **{f"subnets_{k}": v for k, v in count.items()},
                "newest_minutes": min((s["age_minutes"] for s in subs), default=None),
                "oldest_minutes": max((s["age_minutes"] for s in subs), default=None),
                "per_subnet": [{k: s[k] for k in ("netuid", "name", "block", "age_minutes",
                                                   "interval_minutes", "status", "coverage_24h")}
                               for s in subs]}

    @app.get("/api/subnets")
    def subnets() -> list[dict]:
        """Monitored subnets with name, size and the age of the latest snapshot.

        ``accuracy_measured`` says whether the published accuracy report covers the
        subnet; subnets added later show their warnings as not yet measured.
        """
        measured = _measured_netuids()
        return [{**s, "accuracy_measured": s["netuid"] in measured}
                for s in subnets_now()]

    def _measured_netuids() -> set[int]:
        try:
            a = json.loads(Path(accuracy_path).read_text()) if accuracy_path else {}
        except (OSError, ValueError):
            return set()
        return {int(x["netuid"]) for x in a.get("subnets", []) if "netuid" in x}

    cache: dict[str, tuple] = {}  # (time, answer[, snapshot version])
    refreshing: set[str] = set()
    refresh_lock = threading.Lock()

    def _explore_now() -> dict:
        out = service.explore(store(), _measured_netuids())
        out["measured_subnets"] = sorted(_measured_netuids())
        return out

    def _examples_now() -> dict:
        return service.examples(store())

    failed: dict[str, float] = {}

    def snapshot_version() -> int:
        try:
            return store().newest_snapshot_id()
        except Exception:  # noqa: BLE001 - a missing version only means no early refresh
            return -1

    def stale_while_refreshing(key: str, compute, max_age: float = 600) -> Any:
        """Serve the last answer at once; when it is older than ``max_age``, or a new
        snapshot was saved since it was picked, pick a new one in one background
        thread (never two at a time for the same key). Only the very first request
        after a start waits for the work."""
        version = snapshot_version()
        hit = cache.get(key)
        if hit is None:
            with refresh_lock:
                hit = cache.get(key)
                if hit is None:
                    out = compute()
                    cache[key] = (time.time(), out, version)
                    return out
        if time.time() - hit[0] >= max_age or (len(hit) > 2 and hit[2] != version):
            with refresh_lock:
                start = key not in refreshing
                refreshing.add(key)
            if start:
                def work():
                    try:
                        cache[key] = (time.time(), compute(), version)
                        failed.pop(key, None)
                    except Exception:  # keep serving the old answer; next request retries
                        failed[key] = time.time()
                    finally:
                        with refresh_lock:
                            refreshing.discard(key)
                threading.Thread(target=work, name=f"refresh-{key}", daemon=True).start()
        return hit[1]

    def warm() -> None:
        # Pick the examples once after start, so the first visitor does not wait.
        try:
            stale_while_refreshing("explore", _explore_now)
        except Exception:
            pass
        # Read each subnet's last week of eviction lines once, so the first timeline
        # of any miner reads only that miner's rows.
        try:
            s = store()
            for net in s.netuids():
                head = s.latest_block(net)
                if head is None:
                    continue
                start = head - int(7 * 86400 / 12)
                ids = [r[0] for r in s._conn.execute(
                    "SELECT id FROM snapshots WHERE netuid = ? AND block >= ? AND block <= ?",
                    (net, start, head))]
                line_cache.fill(s, net, ids)
        except Exception:
            pass

    if warm_examples:
        threading.Thread(target=warm, name="warm-explore", daemon=True).start()

    @app.get("/api/examples")
    def examples() -> dict:
        """One real healthy, at-risk and critical miner to try, from the latest snapshots."""
        return stale_while_refreshing("examples", _examples_now)

    @app.get("/api/explore")
    def explore() -> dict:
        """A real example for every feature, for the Explore page, picked from the
        latest snapshots. Refreshed in the background every 10 minutes; the answer
        says when it was picked."""
        out = stale_while_refreshing("explore", _explore_now)
        picked_at = cache.get("explore", (time.time(),))[0]
        out = {**out, "picked_at": picked_at, "refresh_failed_at": failed.get("explore")}
        if time.time() - picked_at > 900:
            # An old pick (the newest pick failed): drop live examples that no longer hold.
            out = service.drop_gone_examples(store(), out)
        return out

    @app.get("/api/docs", include_in_schema=False)
    def docs():
        return RedirectResponse("/#/api")

    @app.get("/api/subnet/{netuid}/neurons")
    def subnet_neurons(netuid: int) -> dict:
        """Every neuron on the subnet as a light row (health, risk, place, emission trend)."""
        head = store().latest_block(netuid)
        key = f"neurons:{netuid}:{head}"
        hit = cache.get(key)
        if hit:
            return hit[1]
        out = answer(service.subnet_neurons(store(), netuid))
        for k in [k for k in cache if k.startswith(f"neurons:{netuid}:")]:
            cache.pop(k)
        cache[key] = (time.time(), out)
        return out

    @app.get("/api/subnet/{netuid}/registrations")
    def subnet_registrations(netuid: int) -> dict:
        """Registrations per UTC hour over the recorded range, unobserved hours marked."""
        head = store().latest_block(netuid)
        key = f"regs:{netuid}:{head}"
        hit = cache.get(key)
        if hit:
            return hit[1]
        out = analytics.registration_hours(store(), netuid)
        for k in [k for k in cache if k.startswith(f"regs:{netuid}:")]:
            cache.pop(k)
        cache[key] = (time.time(), out)
        return out

    @app.get("/api/compare/{netuid}")
    def compare(netuid: int, a: str, b: str | None = None) -> dict:
        """Two neurons side by side from the same snapshot, with reference groups."""
        table = subnet_neurons(netuid)
        return answer(service.compare(store(), netuid, hotkey_ok(a),
                                      hotkey_ok(b) if b else None, table=table))

    @app.get("/api/subnet/{netuid}/changes")
    def subnet_changes(netuid: int, days: float = 14.0) -> dict:
        """Changes to the subnet's registration, eviction and scoring settings."""
        return answer(service.rule_changes(store(), netuid, min(max(days, 1.0), 30.0)))

    @app.get("/api/lookup/{address}")
    def lookup(address: str) -> dict:
        """What a public address is on the recorded subnets: hotkey, coldkey or both."""
        return service.lookup(store(), hotkey_ok(address))

    @app.get("/api/portfolio/{coldkey}.csv", response_class=PlainTextResponse)
    def portfolio_csv(coldkey: str):
        """The same portfolio as CSV."""
        p = service.portfolio(store(), hotkey_ok(coldkey))
        cols = ["netuid", "uid", "hotkey", "role", "operational_score", "eviction_risk", "rank",
                "candidates", "eta_hours", "immunity_hours", "emission_alpha",
                "emission_change_pct_24h", "validators_weighting", "data_status"]
        rows = [",".join(cols)] + [",".join("" if r.get(c) is None else str(r.get(c))
                                            for c in cols) for r in p["neurons"]]
        return PlainTextResponse("\n".join(rows) + "\n", media_type="text/csv",
                                 headers={"Content-Disposition":
                                          'attachment; filename="neuron-doctor-portfolio.csv"'})

    @app.get("/api/portfolio/{coldkey}")
    def portfolio(coldkey: str) -> dict:
        """Every neuron a coldkey owns on the recorded subnets, most at risk first."""
        return service.portfolio(store(), hotkey_ok(coldkey))

    @app.get("/api/find/{hotkey}")
    def find(hotkey: str) -> list[dict]:
        """Subnets where this hotkey is registered now, with its uid and role."""
        return service.find_hotkey(store(), hotkey_ok(hotkey))

    @app.get("/api/diagnosis/{netuid}/{hotkey}")
    def diagnosis(netuid: int, hotkey: str, block: int | None = None) -> dict:
        """Health score, eviction place and time left, likely causes with on-chain evidence.

        With ``block``, the diagnosis as of the last snapshot at or before that block;
        if none is kept, a 404 says so rather than showing the latest data.
        """
        return answer(service.diagnosis(store(), netuid, hotkey_ok(hotkey), block))

    @app.get("/api/line/{netuid}")
    def line(netuid: int, top: int = 10) -> dict:
        """The neurons next in line to be evicted, and whose immunity ends soon."""
        return answer(service.eviction_line(store(), netuid, min(max(top, 1), 50)))

    @app.get("/api/survival/{netuid}/{hotkey}")
    def survival(netuid: int, hotkey: str, change: float = 0.0, block: int | None = None) -> dict:
        """Place in line and time left if emission or the registration rate changed.
        With ``block``, computed on the snapshot at or before that block."""
        if not -100 < change <= 1000:
            raise HTTPException(422, "change must be between -100 and 1000 percent")
        extra = (change,) if change else ()
        return answer(service.survival(store(), netuid, hotkey_ok(hotkey), extra, block=block))

    @app.get("/api/tour")
    def tour() -> dict:
        """The guided tour's fixed, recorded mainnet cases (block, UID, recording time)."""
        hit = cache.get("tour")
        if hit and time.time() - hit[0] < 3600:
            return hit[1]
        out = service.tour(store())
        cache["tour"] = (time.time(), out)
        return out

    @app.get("/api/xray/{netuid}/{hotkey}")
    def xray(netuid: int, hotkey: str, block: int | None = None) -> dict:
        """Each validator's weight on this miner now (or at ``block``) and up to a day
        earlier, and who stopped. With ``block`` the answer is pinned to that block, so
        a link to it shows the same case later."""
        return service.validator_xray(store(), netuid, hotkey_ok(hotkey), block=block)

    timelines: dict[tuple, dict] = {}
    line_cache = LineCache()

    @app.get("/api/timeline/{netuid}/{hotkey}")
    def timeline(netuid: int, hotkey: str) -> dict:
        """What changed for this hotkey over the last week, in order."""
        hotkey = hotkey_ok(hotkey)
        head = store().latest_block(netuid)
        key = (netuid, hotkey, head)
        if key not in timelines:
            if len(timelines) > 512:
                timelines.clear()
            timelines[key] = answer(service.timeline(store(), netuid, hotkey,
                                                     line_cache=line_cache))
        return timelines[key]

    def static_json(path: str | None, what: str) -> Any:
        if not path or not Path(path).exists():
            raise HTTPException(404, f"no {what} published yet")
        return json.loads(Path(path).read_text(encoding="utf-8"))

    @app.get("/api/ondemand/{netuid}")
    def on_demand(netuid: int, hotkey: str | None = None, top: int = 10) -> Any:
        """On-demand diagnosis: one live snapshot of a subnet the collector does not
        record (the eviction line, and the hotkey's place in it). A recorded subnet
        answers with ``mode`` "Continuous monitoring" and where its full diagnosis is.
        At most 20 new chain reads an hour, each subnet cached for 20 minutes; a 503
        with Retry-After means no new read is possible now."""
        from ..ondemand import Busy

        if ondemand is None:
            raise HTTPException(404, "on-demand diagnosis is not turned on for this server")
        try:
            out = ondemand.diagnose(netuid, hotkey, min(max(top, 1), 50))
        except Busy as b:
            return JSONResponse({"detail": f"No new chain read now: {b.reason}.",
                                 "retry_after_seconds": b.retry_after},
                                status_code=503, headers={"Retry-After": str(b.retry_after)})
        if "error" in out:
            raise HTTPException(out.get("status", 404), out["error"])
        return out

    @app.get("/api/ondemand-stats")
    def on_demand_stats() -> dict:
        """Anonymous counts of on-demand questions per subnet (no hotkeys or addresses)."""
        if ondemand is None:
            raise HTTPException(404, "on-demand diagnosis is not turned on for this server")
        return ondemand.stats()

    @app.get("/api/accuracy")
    def accuracy() -> Any:
        """Replay of every recorded deregistration: recall, precision, lead time."""
        return static_json(accuracy_path, "accuracy report")

    @app.get("/api/rca-accuracy")
    def rca_accuracy() -> Any:
        """How often root cause analysis names the reason for a miner's emission drop,
        against a weight-level attribution of each drop (summary only)."""
        path = str(Path(accuracy_path).parent / "rca-accuracy.json") if accuracy_path else None
        if not path or not Path(path).exists():
            # Not an error: the measurement has not been run yet. A 404 here showed up
            # as a failed request in every browser that opened the accuracy page.
            return {"available": False, "message": "No root cause accuracy result yet."}
        data = static_json(path, "root cause accuracy report")
        data["available"] = True
        pro = Path(path).parent / "rca-prospective"
        for name in ("manifest", "score"):
            f = pro / f"{name}.json"
            if f.exists():
                data[f"prospective_{name}"] = json.loads(f.read_text(encoding="utf-8"))
        for s in data.get("subnets", []):
            s.pop("events_list", None)
        return data

    @app.get("/api/chain-verification")
    def chain_verification() -> Any:
        """The eviction model checked against the chain: the rule beside subtensor's,
        every recorded eviction, and the effect of the 25 Dec code change, kept apart."""
        path = (str(Path(accuracy_path).parent / "chain-verification.json")
                if accuracy_path else None)
        if not path or not Path(path).exists():
            return {"available": False, "message": "No chain verification result yet."}
        data = static_json(path, "chain verification")
        data["available"] = True
        return data

    @app.get("/api/prospective")
    def prospective() -> Any:
        """The prospective test: warnings logged when made by frozen rules, scored later."""
        from ..prospective import score

        if not prospective_path or not (Path(prospective_path) / "manifest.json").exists():
            raise HTTPException(404, "no prospective log yet")
        hit = cache.get("prospective")
        if hit and time.time() - hit[0] < 300:
            return hit[1]
        if not (Path(prospective_path) / "log.jsonl").exists():
            raise HTTPException(404, "the prospective log has no records yet")
        from ..prospective import eviction_blocks_from

        out = score(prospective_path, eviction_blocks_from(store()))
        cache["prospective"] = (time.time(), out)
        return out

    @app.get("/api/accuracy.csv", response_class=PlainTextResponse)
    def accuracy_csv():
        """The accuracy report, one row per subnet, as CSV."""
        a = static_json(accuracy_path, "accuracy report")
        cols = ["netuid", "snapshots", "first_block", "last_block", "deregistrations_observed",
                "deregistrations_evaluated", "warned_before_deregistration", "recall",
                "eviction_warnings_judged", "unnecessary_warnings", "warning_precision",
                "eviction_incidents_judged", "unnecessary_incidents", "incident_precision",
                "median_lead_hours", "median_lead_hours_upper", "unnecessary_per_hotkey_week",
                "same_hotkey_reregistrations", "recall_matched_by_hotkey", "excluded"]
        rows = [",".join(cols)]
        for s in a.get("subnets", []):
            blocks = s.get("blocks") or [None, None]
            excluded = ";".join(f"{k}={v}" for k, v in
                                (s.get("deregistrations_excluded") or {}).items())
            row = {**s, "first_block": blocks[0], "last_block": blocks[1], "excluded": excluded,
                   "recall_matched_by_hotkey": (s.get("matched_by_hotkey") or {}).get("recall")}
            rows.append(",".join("" if row.get(c) is None else str(row.get(c)) for c in cols))
        return PlainTextResponse("\n".join(rows) + "\n", media_type="text/csv",
                                 headers={"Content-Disposition":
                                          'attachment; filename="neuron-doctor-accuracy.csv"'})

    @app.get("/api/replay")
    def replay() -> Any:
        """The recorded subnet 102 eviction, frame by frame, with the alerts sent."""
        return static_json(replay_path, "incident replay")

    if STATIC.exists():
        app.mount("/static", StaticFiles(directory=STATIC), name="static")

        @app.get("/", include_in_schema=False)
        def index():
            return HTMLResponse(versioned(STATIC / "index.html"))

    return app
