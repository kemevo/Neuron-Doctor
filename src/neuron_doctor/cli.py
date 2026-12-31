"""Command line: ``neuron-doctor <command>``."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import typer
from rich.console import Console

from .config import Config, ConfigError, load_config
from .store import Store

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Explains why a Bittensor miner or validator is not earning.",
)
console = Console()


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # httpx logs every request URL at INFO, and a Telegram URL contains the bot
    # token. Keep HTTP client logs at WARNING, even in verbose mode.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


def _config(path: Path) -> Config:
    try:
        return load_config(path)
    except ConfigError as exc:
        console.print(f"[red]config error:[/red] {exc}")
        raise typer.Exit(2) from exc


def _source(cfg: Config):
    from .chain import BittensorSource, ChainError

    try:
        return BittensorSource(
            cfg.network,
            fallback_endpoints=cfg.fallback_endpoints,
            archive_endpoints=cfg.archive_endpoints,
            min_interval_s=cfg.collect.min_request_interval_s,
        )
    except ChainError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc


def _monitor(cfg: Config, store: Store):
    from .monitor import Monitor
    from .notify import LogNotifier, TelegramNotifier

    notifier = LogNotifier()
    if cfg.telegram.enabled:
        token, chat = cfg.telegram.token(), cfg.telegram.chat_id()
        if token and chat:
            notifier = TelegramNotifier(token, chat)
        else:
            console.print(
                f"[yellow]telegram enabled but {cfg.telegram.token_env} or "
                f"{cfg.telegram.chat_id_env} is not set; alerts go to the log[/yellow]"
            )
    from .alerts import AlertEngine

    monitor = Monitor(store, cfg.watch, notifier,
                      engine=AlertEngine(preliminary=cfg.telegram.preliminary_warnings))
    monitor.prime()
    return monitor


@app.command()
def collect(
    config: Path = typer.Option("config.yaml", "--config", "-c", help="YAML config file."),
    once: bool = typer.Option(False, help="Collect one snapshot per subnet and exit."),
    backfill_days: float = typer.Option(
        0.0, help="Before collecting, read this many past days from an archive node."
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Record subnet snapshots into the SQLite database."""
    from .collector import Collector

    _setup_logging(verbose)
    cfg = _config(config)
    netuids = cfg.all_netuids
    if not netuids:
        console.print("[red]no subnets to collect: set collect.netuids or watch[/red]")
        raise typer.Exit(2)
    store = Store(cfg.db_path)
    monitor = _monitor(cfg, store) if cfg.watch and not once else None
    exporter = None
    if cfg.metrics.enabled and not once:
        from .metrics import MetricsExporter

        exporter = MetricsExporter(store, cfg.watch, netuids)
        exporter.update()
        exporter.serve(cfg.metrics.port, cfg.metrics.addr)

    def on_cycle(_results):
        if monitor:
            monitor.poll()
        if exporter:
            exporter.update()

    collector = Collector(
        _source(cfg),
        store,
        netuids,
        interval_blocks=cfg.collect.interval_blocks,
        with_weights=cfg.collect.with_weights,
        heartbeat_path=cfg.heartbeat_path,
        on_cycle=on_cycle if (monitor or exporter) else None,
    )
    if backfill_days > 0:
        for netuid in netuids:
            n = collector.backfill(netuid, backfill_days)
            console.print(f"backfill netuid {netuid}: {n} snapshots")
    if once:
        results = collector.collect_once()
        console.print_json(json.dumps({str(k): v for k, v in results.items()}))
        bad = [k for k, v in results.items() if v.startswith("error")]
        raise typer.Exit(1 if bad and len(bad) == len(results) else 0)
    collector.run()


@app.command("rank-subnets")
def rank_subnets(
    config: Path = typer.Option("config.yaml", "--config", "-c"),
    top: int = typer.Option(10, help="How many subnets to show."),
    hours: float = typer.Option(24.0, help="Look-back window for registrations."),
) -> None:
    """Rank subnets by recent registrations (i.e. how often neurons get evicted)."""
    from .chain import ChainError

    cfg = _config(config)
    src = _source(cfg)
    head = src.current_block()
    window = int(hours * 300)
    rows = []
    for netuid in src.netuids():
        if netuid == 0:
            continue
        try:
            snap = src.snapshot(netuid, with_weights=False)
        except ChainError as exc:
            console.print(f"[yellow]netuid {netuid}: {exc}[/yellow]")
            continue
        recent = sum(1 for n in snap.neurons if head - n.block_at_registration <= window)
        rows.append((recent, netuid, snap.num_uids, snap.max_uids, snap.immunity_period, snap.name))
    rows.sort(reverse=True)
    out = [
        {"netuid": n, "registrations": r, "uids": f"{u}/{m}", "immunity": i, "name": name}
        for r, n, u, m, i, name in rows[:top]
    ]
    console.print_json(json.dumps({"head": head, "window_blocks": window, "top": out}))


@app.command("inspect-chain")
def inspect_chain(
    netuid: int = typer.Argument(..., help="Subnet to inspect."),
    config: Path = typer.Option("config.yaml", "--config", "-c"),
) -> None:
    """Print the raw field names the live chain returns (adapter self-check)."""
    cfg = _config(config)
    console.print_json(json.dumps(_source(cfg).raw_shape(netuid), default=str))


@app.command("db-stats")
def db_stats(
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="SQLite database."),
) -> None:
    """Show what the database holds."""
    if not db.exists():
        console.print(f"[red]no database at {db}[/red]")
        raise typer.Exit(2)
    with Store(db) as store:
        stats = store.stats()
        stats["last_run"] = store.last_run()
    console.print_json(json.dumps(stats))


@app.command()
def simulate(
    out: Path = typer.Option("data/simulated.sqlite", help="Where to write the database."),
    hours: float = typer.Option(48.0, help="How many hours to simulate."),
    step_blocks: int = typer.Option(100, help="Blocks between snapshots."),
) -> None:
    """Write a synthetic, reproducible database (no network needed)."""
    from .fake import SimulatedSubnet

    if out.exists():
        out.unlink()
    sim = SimulatedSubnet()
    sim.make_dark(uid=10, at_block=sim.start_block + 1500)
    sim.make_stale(uid=1, at_block=sim.start_block + 3000)
    steps = int(hours * 300 / step_blocks)
    with Store(out) as store:
        for _ in range(steps):
            store.save(sim.snapshot())
            sim.advance(step_blocks)
    console.print(f"wrote {steps} snapshots of netuid {sim.netuid} to {out}")


def _print_report(report) -> None:
    color = {"critical": "red", "warn": "yellow", "info": "cyan", "ok": "green"}[report.worst]
    console.print(
        f"[bold]netuid {report.netuid}[/bold] hotkey {report.hotkey} "
        f"uid {report.uid} role {report.role} block {report.block}"
    )
    op = report.operational_score
    color = "green" if op >= 85 else "yellow" if op >= 60 else "red"
    risk = report.eviction_risk
    rc = {"critical": "red", "warn": "yellow", "watch": "yellow"}.get(risk["level"], "green")
    place = (f" (place {risk['rank']} of {risk['candidates']})" if risk["rank"] else "")
    if report.uid is None:
        console.print(f"[red]{risk['level'].replace('_', ' ')}[/red]")
    else:
        console.print(f"operational health [{color}]{report.operational_score}/100[/{color}] · "
                      f"eviction risk [{rc}]{risk['level']}[/{rc}]{place}")
    for f in report.findings:
        c = {"critical": "red", "warn": "yellow", "info": "cyan"}[f.severity]
        console.print(f"[{c}]{f.severity.upper():8}[/{c}] {f.code}: {f.title}")
        console.print(f"          evidence: {json.dumps(f.evidence)}")
        if f.suggestion:
            console.print(f"          next step: {f.suggestion}")
    if not report.findings:
        console.print("[green]no problems found[/green]")


def _print_causes(d) -> None:
    if d.headline:
        console.print(f"\n[bold]{d.headline}[/bold]")
    for c in d.causes:
        console.print(f"likely cause ({c.confidence}): {c.title}")
        console.print(f"          {c.explanation}")
        for e in c.evidence:
            ref = (f" ({e.reference_kind}: {e.reference})"
                   if e.reference is not None else "")
            console.print(f"          evidence: {e.what} = {e.value}{ref} at block {e.block}")
        console.print(f"          fix: {c.fix}")
    for c in getattr(d, "context", []):
        console.print(f"context (not a cause): {c.title}")
        console.print(f"          {c.explanation}")


@app.command("check")
def check_cmd(
    netuid: int = typer.Argument(...),
    hotkey: str = typer.Argument(...),
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="Recorded data to use."),
    block: int = typer.Option(None, help="Diagnose as of this block (default: latest)."),
    role: str = typer.Option("auto", help="auto | miner | validator"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
) -> None:
    """Diagnose one hotkey from recorded data."""
    from dataclasses import asdict

    from .rca import diagnose
    from .replay import HISTORY_WINDOW

    with Store(db) as store:
        snap = store.latest(netuid, at_or_before=block)
        if snap is None:
            console.print(f"[red]no data for netuid {netuid} in {db}[/red]")
            raise typer.Exit(2)
        history = list(store.iter_snapshots(netuid, snap.block - HISTORY_WINDOW, snap.block))
    d = diagnose(snap, hotkey, history, role=role)
    report = d.health
    if as_json:
        out = asdict(report)
        out["score"] = report.score
        out["operational_score"] = report.operational_score
        out["eviction_risk"] = report.eviction_risk
        out["headline"] = d.headline
        out["causes"] = [
            {**asdict(c), "confidence": c.confidence} for c in d.causes
        ]
        out["context"] = [asdict(c) for c in d.context]
        out["subnet_emission"] = d.subnet
        out["rca_version"] = d.rca_version
        console.print_json(json.dumps(out, default=str))
    else:
        _print_report(report)
        _print_causes(d)


@app.command("timeline")
def timeline_cmd(
    netuid: int = typer.Argument(...),
    hotkey: str = typer.Argument(...),
    db: Path = typer.Option("data/neuron-doctor.sqlite"),
) -> None:
    """Incident timeline for one hotkey."""
    from datetime import UTC, datetime

    from .timeline import build_timeline

    with Store(db) as store:
        snaps = list(store.iter_snapshots(netuid))
    if not snaps:
        console.print(f"[red]no data for netuid {netuid}[/red]")
        raise typer.Exit(2)
    for e in build_timeline(snaps, hotkey):
        when = datetime.fromtimestamp(e.at, UTC).strftime("%Y-%m-%d %H:%M UTC")
        console.print(f"{when}  block {e.block:>9}  {e.kind:22} {json.dumps(e.detail)}")


@app.command("replay")
def replay_cmd(
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="Recorded data to replay."),
    netuid: list[int] = typer.Option(None, help="Subnet(s); default: all in the database."),
    hotkey: list[str] = typer.Option(None, help="Watch only these hotkeys."),
    show_alerts: bool = typer.Option(False, help="Print every alert."),
    warn_hours: float = typer.Option(None, help="Override: warn when eviction is this close."),
    critical_hours: float = typer.Option(None, help="Override: critical when this close."),
    warn_rank: int = typer.Option(None, help="Override: warn at this place in line or nearer."),
    confirm: int = typer.Option(2, help="Readings needed before a warning opens."),
    urgent: bool = typer.Option(True, help="Critical eviction risk opens on the first reading."),
    horizon_hours: float = typer.Option(48.0, help="Window that makes a warning 'necessary'."),
    out: Path = typer.Option(None, help="Also write an accuracy report (JSON) for the web app."),
) -> None:
    """Re-run the engine over recorded data and score its eviction warnings.

    The override options exist to tune thresholds on real data; they do not
    change the live configuration.
    """
    from . import health
    from .alerts import AlertEngine
    from .replay import replay

    if warn_hours is not None:
        health.EVICTION_WARN_HOURS = warn_hours
    if critical_hours is not None:
        health.EVICTION_CRITICAL_HOURS = critical_hours
    if warn_rank is not None:
        health.EVICTION_WARN_RANK = warn_rank

    with Store(db) as store:
        netuids = netuid or store.netuids()
        results = []
        for n in netuids:
            if not store.blocks(n):
                continue
            snaps = store.iter_snapshots(n)  # streamed, not held in memory
            res = replay(
                snaps,
                hotkeys=set(hotkey) if hotkey else None,
                engine=AlertEngine(confirm=confirm, urgent_eviction=urgent),
                horizon_hours=horizon_hours,
            )
            results.append(res.summary())
            if show_alerts:
                for a in res.alerts:
                    console.print(
                        f"block {a.block} {a.kind:11} {a.severity:8} {a.code:22} "
                        f"{a.hotkey[:10]} {a.title}"
                    )
    if out is not None:
        from .replay import accuracy_report

        out.write_text(json.dumps(accuracy_report(results)), encoding="utf-8")
    console.print_json(json.dumps(results))


@app.command("telegram-setup")
def telegram_setup(
    config: Path = typer.Option("config.yaml", "--config", "-c"),
    test: bool = typer.Option(False, help="Also send a test message to the configured chat."),
) -> None:
    """Show chat ids that have messaged your bot, and optionally send a test message."""
    import httpx

    cfg = _config(config)
    token = cfg.telegram.token()
    if not token:
        console.print(f"[red]set {cfg.telegram.token_env} first (in .env)[/red]")
        raise typer.Exit(2)
    try:
        resp = httpx.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=10)
    except httpx.HTTPError as exc:
        console.print(f"[red]could not reach Telegram: {type(exc).__name__}[/red]")
        raise typer.Exit(1) from exc
    if resp.status_code != 200:
        console.print(f"[red]Telegram answered HTTP {resp.status_code} (check the token)[/red]")
        raise typer.Exit(1)
    chats = {}
    for upd in resp.json().get("result", []):
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if "id" in chat:
            chats[chat["id"]] = chat.get("username") or chat.get("title") or chat.get("type")
    if not chats:
        console.print("no chats yet: send any message to the bot, then run this again")
    for cid, name in chats.items():
        console.print(f"chat id {cid}  ({name})")
    if test:
        from .notify import TelegramNotifier

        chat_id = cfg.telegram.chat_id()
        if not chat_id:
            console.print(f"[red]set {cfg.telegram.chat_id_env} to send a test[/red]")
            raise typer.Exit(2)
        ok = TelegramNotifier(token, chat_id).send("✅ Neuron Doctor is connected.")
        console.print("test message sent" if ok else "[red]test message failed[/red]")


@app.command("suggest-watch")
def suggest_watch(
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="Recorded data."),
    netuid: list[int] = typer.Option(None, help="Subnet(s); default: all in the database."),
    out: Path = typer.Option(None, help="Write the YAML here instead of printing it."),
) -> None:
    """Suggest watch targets (at-risk miner, mid miner, top validator) per subnet."""
    from .suggest import suggest_targets, to_yaml

    targets = []
    with Store(db) as store:
        for n in netuid or store.netuids():
            snap = store.latest(n)
            if snap is not None:
                targets += suggest_targets(snap)
    text = to_yaml(targets)
    if out:
        out.write_text(text, encoding="utf-8")
        console.print(f"wrote {len(targets)} targets to {out}")
    else:
        console.print(text, markup=False, highlight=False)


@app.command("export-openmetrics")
def export_openmetrics(
    out: Path = typer.Option(..., help="File to write (OpenMetrics text)."),
    config: Path = typer.Option("config.yaml", "--config", "-c"),
    db: Path = typer.Option(None, help="Database (default: db_path from the config)."),
    until: float = typer.Option(None, help="Only snapshots before this unix time."),
) -> None:
    """Write recorded history as OpenMetrics for promtool (Prometheus backfill)."""
    from .history_export import collect_samples, write_openmetrics

    cfg = _config(config)
    with Store(db or cfg.db_path) as store:
        samples = collect_samples(store, store.netuids(), cfg.watch, until=until)
    with out.open("w", encoding="utf-8") as fh:
        n = write_openmetrics(samples, fh)
    console.print(f"wrote {n} samples to {out}")


@app.command("export-dataset")
def export_dataset(
    out: Path = typer.Option(..., help="New SQLite file to write (.gz to compress)."),
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="Recorded data to copy from."),
    netuid: list[int] = typer.Option(..., help="Subnet(s) to copy."),
    start_block: int = typer.Option(None, help="First block to include."),
    end_block: int = typer.Option(None, help="Last block to include."),
) -> None:
    """Copy part of the recorded data into a small, shareable dataset."""
    from .dataset import export_dataset as run

    n = run(db, out, netuid, start_block, end_block)
    console.print(f"wrote {n} snapshots to {out}")


@app.command("build-dataset")
def build_dataset(
    out: Path = typer.Option(..., help="Dataset to write (.gz to compress)."),
    netuid: int = typer.Option(..., help="Subnet to read."),
    start_block: int = typer.Option(..., help="First block."),
    end_block: int = typer.Option(..., help="Last block."),
    step: int = typer.Option(100, help="Blocks between snapshots."),
    hotkey: str = typer.Option(None, help="Hotkey the demo follows."),
    story: str = typer.Option(None, help="One line shown at the top of the demo."),
    config: Path = typer.Option(None, "--config", "-c", help="Optional config (endpoints)."),
    verbose: bool = typer.Option(False, "-v"),
) -> None:
    """Rebuild a dataset straight from public chain data (needs an archive node)."""
    import tempfile

    from .collector import Collector
    from .dataset import export_dataset

    _setup_logging(verbose)
    cfg = _config(config) if config else Config()
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "fetch.sqlite"
        with Store(db) as store:
            collector = Collector(_source(cfg), store, [netuid], interval_blocks=step)
            n = collector.backfill(
                netuid, 0, step, start_block=start_block, end_block=end_block
            )
        console.print(f"read {n} snapshots of netuid {netuid}")
        notes = {"netuid": netuid, "start_block": start_block, "end_block": end_block}
        if hotkey:
            notes["hotkey"] = hotkey
        if story:
            notes["story"] = story
        export_dataset(db, out, [netuid], notes=notes)
    console.print(f"wrote {out}")


@app.command("demo")
def demo_cmd(
    dataset: Path = typer.Option(
        Path("demo/sn102-eviction.sqlite.gz"), help="Dataset from export-dataset."
    ),
    netuid: int = typer.Option(None, help="Subnet (default: from the dataset's notes)."),
    hotkey: str = typer.Option(None, help="Hotkey (default: from the dataset's notes)."),
) -> None:
    """Replay a recorded incident: the alerts the engine sends, the timeline, the diagnosis."""
    from datetime import UTC, datetime

    from .dataset import open_dataset
    from .rca import diagnose
    from .replay import HISTORY_WINDOW, replay
    from .timeline import build_timeline

    def when(ts: float) -> str:
        return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d %H:%M UTC")

    with open_dataset(dataset) as (store, notes):
        netuid = netuid if netuid is not None else notes.get("netuid")
        hotkey = hotkey or notes.get("hotkey")
        if netuid is None or not hotkey:
            console.print("[red]give --netuid and --hotkey (the dataset has no notes)[/red]")
            raise typer.Exit(2)
        if notes.get("story"):
            console.print(f"[bold]{notes['story']}[/bold]\n")

        console.rule("Alerts the engine sends (replayed over the recording)")
        res = replay(store.iter_snapshots(netuid), hotkeys={hotkey})
        mine = [a for a in res.alerts if a.hotkey == hotkey]
        for a in mine:
            console.print(f"{when(a.at)}  {a.kind:9} {a.severity:8} {a.code:16} {a.title}")
        if not mine:
            console.print("no alerts for this hotkey")

        console.rule("Incident timeline")
        for e in build_timeline(list(store.iter_snapshots(netuid)), hotkey):
            console.print(f"{when(e.at)}  {e.kind:22} {json.dumps(e.detail)}")

        opened = [a for a in mine if a.kind == "open" and a.code != "NOT_REGISTERED"]
        first_any = opened[0] if opened else None
        first = next((a for a in opened if a.code == "EVICTION_RISK"), first_any)
        if first is not None:
            console.rule(f"Diagnosis at the first {first.code} alert (block {first.block})")
            snap = store.latest(netuid, at_or_before=first.block)
            history = list(
                store.iter_snapshots(netuid, snap.block - HISTORY_WINDOW, snap.block)
            )
            d = diagnose(snap, hotkey, history)
            _print_report(d.health)
            _print_causes(d)
            evicted = [a for a in mine if a.code == "NOT_REGISTERED" and a.kind == "open"]
            if evicted:
                gone = evicted[0].at
                console.print()
                if first_any is not first:
                    hours = (gone - first_any.at) / 3600
                    console.print(
                        f"[bold]first problem ({first_any.code}) flagged {hours:.1f} h "
                        f"before the deregistration[/bold]"
                    )
                console.print(
                    f"[bold]{first.code} warning sent {(gone - first.at) / 3600:.1f} h "
                    f"before the deregistration[/bold]"
                )

        console.rule("Score over the whole recording, all hotkeys")
        console.print_json(json.dumps(replay(store.iter_snapshots(netuid)).summary()))


@app.command("audit-evictions")
def audit_evictions(
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="Recorded data."),
    netuid: list[int] = typer.Option(None, help="Subnet(s); default: all."),
    details: bool = typer.Option(False, help="Print every immune deregistration."),
) -> None:
    """Compare each recorded deregistration with the tool's eviction model."""
    from .audit import audit

    out = []
    with Store(db) as store:
        for n in netuid or store.netuids():
            if not store.blocks(n):
                continue
            res = audit(store.iter_snapshots(n))
            out.append(res.summary())
            if details:
                for c in res.checks:
                    if c.category != "not_immune":
                        console.print(json.dumps(c.__dict__))
    console.print_json(json.dumps(out))


@app.command("chain-verification")
def chain_verification_cmd(
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="Recorded data."),
    out: Path = typer.Option(None, help="Write the JSON here (the site reads it)."),
) -> None:
    """Check the eviction model against the chain: rule, observed evictions, code change."""
    from .chain_verify import verify

    with Store(db) as store:
        result = verify(store)
    text = json.dumps(result, indent=1)
    if out:
        out.write_text(text)
    t = result["observed"]["totals"]
    console.print(f"{t['evictions']} evictions, {t['hotkey_swaps']} hotkey swaps, "
                  f"{t['unexplained']} unexplained; code check: "
                  f"{result['code']['totals']['line_differs']} of "
                  f"{result['code']['totals']['full_snapshots']} lines differ")


@app.command("xray")
def xray_cmd(
    netuid: int = typer.Argument(...),
    hotkey: str = typer.Argument(...),
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="Recorded data to use."),
    block: int = typer.Option(None, help="As of this block (default: latest)."),
    window_hours: float = typer.Option(24.0, help="Compare with this much history before."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
) -> None:
    """Validator X-Ray: which validators weight this miner, and which stopped."""
    from dataclasses import asdict

    from .xray import xray

    with Store(db) as store:
        x = xray(store, netuid, hotkey, block, window_blocks=int(window_hours * 300))
    if as_json:
        out = asdict(x)
        out["headline"] = x.headline()
        console.print_json(json.dumps(out))
        return
    console.print(f"[bold]{x.headline()}[/bold]")
    if x.baseline_blocks:
        console.print(f"before = blocks {x.baseline_blocks[0]}-{x.baseline_blocks[1]}, "
                      f"now = block {x.block}")
    for v in x.validators:
        color = {"stopped": "red", "reduced": "yellow"}.get(v.status, "green")
        console.print(
            f"[{color}]{v.status:8}[/{color}] uid {v.uid!s:>4} {v.hotkey[:12]}  "
            f"{v.weight_before:.4f} -> {v.weight_now:.4f}  "
            f"{v.share_of_previous_weight:5.1%} of earlier support"
            + (f"  ({v.reason})" if v.reason else "")
        )
    if x.commit_reveal:
        console.print("note: this subnet uses commit-reveal, so on-chain weights lag the "
                      "validators' current scores.")


@app.command("survival")
def survival_cmd(
    netuid: int = typer.Argument(...),
    hotkey: str = typer.Argument(...),
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="Recorded data to use."),
    block: int = typer.Option(None, help="As of this block (default: latest)."),
    change: list[float] = typer.Option(None, help="Emission change(s) in %, e.g. 15."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
) -> None:
    """Survival simulator: place in line and time left if emission or registrations change."""
    from dataclasses import asdict

    from .simulate import DEFAULT_EMISSION_CHANGES, simulate

    with Store(db) as store:
        snap = store.latest(netuid, at_or_before=block)
        if snap is None:
            console.print(f"[red]no data for netuid {netuid} in {db}[/red]")
            raise typer.Exit(2)
        rate = store.registrations_per_day(netuid, snap.block)
    changes = tuple(sorted({0.0, *DEFAULT_EMISSION_CHANGES, *(change or [])}))
    s = simulate(snap, hotkey, rate, emission_changes=changes)
    if as_json:
        console.print_json(json.dumps(asdict(s)))
        return
    console.print(f"netuid {netuid} block {snap.block}  hotkey {hotkey}")
    if not s.registered:
        console.print("[red]not registered on this subnet[/red]")
        raise typer.Exit(1)
    console.print(f"registrations: {rate:.1f} per day; emission now {s.emission_rao / 1e9:.4f} "
                  "alpha per epoch")
    if s.immunity_blocks_left:
        console.print(f"immune for {s.immunity_blocks_left} more blocks "
                      f"({s.immunity_blocks_left * 12 / 3600:.1f} h)")
    for x in s.scenarios:
        label = (f"registrations +{x.rate_change_pct:.0f}%" if x.rate_change_pct
                 else "now" if not x.emission_change_pct
                 else f"emission +{x.emission_change_pct:g}%")
        eta = f"{x.eta_hours:.1f} h" if x.eta_hours is not None else "-"
        console.print(f"  {label:22} place {x.rank!s:>4} of {x.candidates:<4} about {eta}")
    for t in s.targets:
        if t.emission_rao is None:
            console.print(f"  outside the first {t.places}: fewer candidates than that")
        elif t.already:
            console.print(f"  outside the first {t.places}: already")
        elif t.change_pct is None and t.emission_rao <= 1:
            console.print(f"  outside the first {t.places}: any emission above zero "
                          "(the ones ahead earn nothing either)")
        elif t.change_pct is None:
            console.print(f"  outside the first {t.places}: needs {t.emission_rao / 1e9:.4f} "
                          "alpha per epoch (it earns nothing now)")
        else:
            console.print(f"  outside the first {t.places}: emission +{t.change_pct:.1f}% "
                          f"({t.emission_rao / 1e9:.4f} alpha per epoch)")
    for a in s.assumptions:
        console.print(f"[dim]assumes: {a}[/dim]")


@app.command("mcp")
def mcp_cmd(
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="Recorded data to answer from."),
    api: str = typer.Option(None, help="Answer from this Neuron Doctor site instead of a "
                            "database; used by default when there is no database."),
) -> None:
    """Run the read-only MCP server (stdio) for AI agents."""
    import sys

    from .mcp_server import main
    from .remote import PUBLIC_SITE

    if api is None and not db.exists():
        api = PUBLIC_SITE
        print(f"neuron-doctor: no database at {db}; answering from {api}", file=sys.stderr)
    main(str(db), api)


@app.command("ask")
def ask_cmd(
    hotkey: str = typer.Argument(..., help="The hotkey (SS58 address)."),
    netuid: int = typer.Option(None, help="Subnet; default: every recorded subnet it is on."),
    api: str = typer.Option(None, help="Neuron Doctor site to ask (default: the public one)."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
) -> None:
    """Diagnose a hotkey from a Neuron Doctor site, with nothing to set up."""
    from .remote import PUBLIC_SITE, Remote, RemoteError

    r = Remote(api or PUBLIC_SITE)
    try:
        nets = [netuid] if netuid is not None else [f["netuid"] for f in r.find_hotkey(hotkey)]
        if not nets:
            console.print(f"{hotkey} is not registered on any subnet {r.base} records.\n"
                          f"Recorded subnets: {', '.join(str(s['netuid']) for s in r.subnets())}")
            raise typer.Exit(1)
        out = [r.diagnosis(n, hotkey) for n in nets]
    except RemoteError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(2) from None
    if as_json:
        print(json.dumps(out if netuid is None else out[0], indent=2))
        return
    for d in out:
        _print_remote_diagnosis(d, r.base)


def _print_remote_diagnosis(d: dict, base: str) -> None:
    risk = d.get("eviction_risk") or {}
    data = d.get("data") or {}
    where = f"uid {d['uid']}" if d.get("uid") is not None else "not registered"
    console.print(f"[bold]SN{d['netuid']}[/bold] {d['hotkey']} ({where}, {d.get('role') or '-'})")
    console.print(f"  {d.get('headline', '')}")
    line = f"  eviction risk: {risk.get('level', '-')}"
    if risk.get("rank") is not None:
        line += f", place {risk['rank']} of {risk.get('candidates')}"
    if risk.get("eta_hours") is not None:
        line += f", about {risk['eta_hours']:.1f} h left"
    if risk.get("stage"):
        line += f" ({risk['stage']} warning)"
    console.print(line)
    for c in (d.get("causes") or [])[:3]:
        console.print(f"  - {c.get('title') or c.get('cause')}"
                      + (f" ({c['confidence']})" if c.get("confidence") else ""))
    for a in (d.get("actions") or [])[:3]:
        console.print(f"  → {a if isinstance(a, str) else a.get('title') or a.get('text')}")
    blk = d.get("block") or data.get("block")
    console.print(f"  [dim]block {blk}, {base}/#/check/{d['hotkey']}/{d['netuid']}[/dim]")


@app.command("export-replay")
def export_replay(
    out: Path = typer.Option(..., help="JSON file for the web replay."),
    dataset: Path = typer.Option(Path("demo/sn102-eviction.sqlite.gz"), help="Dataset."),
    netuid: int = typer.Option(None),
    hotkey: str = typer.Option(None),
) -> None:
    """Frame-by-frame incident data for the web app's interactive replay."""
    from . import service
    from .dataset import open_dataset

    with open_dataset(dataset) as (store, notes):
        netuid = netuid if netuid is not None else notes.get("netuid")
        hotkey = hotkey or notes.get("hotkey")
        if netuid is None or not hotkey:
            console.print("[red]give --netuid and --hotkey (the dataset has no notes)[/red]")
            raise typer.Exit(2)
        blocks = store.blocks(netuid, None, None)
        notes = {**notes, "snapshots": len(blocks),
                 "first_block": blocks[0] if blocks else None,
                 "last_block": blocks[-1] if blocks else None}
        data = service.incident_frames(store.iter_snapshots(netuid), hotkey, notes)
    out.write_text(json.dumps(data), encoding="utf-8")
    console.print(f"wrote {len(data['frames'])} frames and {len(data['alerts'])} alerts to {out}")


@app.command("experiment")
def experiment_cmd(
    config: Path = typer.Option(..., "--config", "-c", help="Experiment config (its own db)."),
    main_db: Path = typer.Option("/data/neuron-doctor.sqlite", help="Main collector's database."),
    state: Path = typer.Option(..., help="State file: start time and why it stopped."),
    days: float = typer.Option(7.0, help="Stop after this many days from the first start."),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Time-boxed extra collection that stops on main-collector errors or rate limits."""
    from .collector import Collector
    from .experiment import Guard

    _setup_logging(verbose)
    cfg = _config(config)
    if cfg.watch or cfg.telegram.enabled or cfg.metrics.enabled:
        console.print("[red]the experiment config must have no watch list, Telegram or "
                      "metrics: it sends nothing[/red]")
        raise typer.Exit(2)
    if Path(cfg.db_path).resolve() == main_db.resolve():
        console.print("[red]the experiment needs its own database[/red]")
        raise typer.Exit(2)
    guard = Guard(state, str(main_db), days)
    if guard.finished:
        console.print(f"experiment already stopped: {guard.finished}")
        raise typer.Exit(0)
    store = Store(cfg.db_path)
    collector: Collector | None = None

    def on_cycle(results):
        why = guard.check(results, collector.consecutive_failures)
        if why:
            console.print(f"experiment stopping: {why}")
            collector.stop()

    collector = Collector(_source(cfg), store, cfg.all_netuids,
                          interval_blocks=cfg.collect.interval_blocks,
                          with_weights=cfg.collect.with_weights,
                          heartbeat_path=cfg.heartbeat_path, on_cycle=on_cycle)
    collector.run()


@app.command("strategies")
def strategies_cmd(
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="Recorded data."),
    netuid: list[int] = typer.Option(None, help="Subnet(s); default: all in the database."),
    out: Path = typer.Option(..., help="JSON file for the results."),
) -> None:
    """Shadow comparison of eviction-warning strategies on recorded data (sends nothing)."""
    import datetime as _dt

    from . import strategies as st

    results = []
    with Store(db, read_only=True) as store:
        for n in netuid or store.netuids():
            rec = st.record(store.iter_snapshots(n))
            results.append(st.compare(rec))
            a = results[-1]["strategies"]["A"]
            console.print(f"netuid {n}: {rec.snapshots} snapshots, {a['evaluated']} evictions")
    data = {"generated_at": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%d %H:%M UTC"),
            "engine_commit": __import__("os").environ.get("NEURON_DOCTOR_COMMIT"),
            "method": st.__doc__, "totals": st.totals(results), "subnets": results}
    out.write_text(json.dumps(data, indent=1), encoding="utf-8")
    console.print(f"wrote {out}")


@app.command("rca-accuracy")
def rca_accuracy_cmd(
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="Recorded data."),
    netuid: list[int] = typer.Option(None, help="Subnet(s); default: all in the database."),
    out: Path = typer.Option(..., help="JSON file for the results."),
    events: bool = typer.Option(False, help="Include every event, not only the summary."),
) -> None:
    """How often root cause analysis names the reason a miner's emission dropped."""
    import datetime as _dt
    import os

    from . import rca_eval

    results, all_events = [], []
    with Store(db, read_only=True) as store:
        for n in netuid or store.netuids():
            r = rca_eval.evaluate(store, n)
            all_events += r["events"]
            s = r["summary"]
            console.print(f"netuid {n}: {s['events']} drops, cause named {s['named']}, "
                          f"holds {s['holds']}, contradicted {s['contradicted']}, "
                          f"cannot tell {s['cannot_tell']} ({r['pending']} still in their window)")
            results.append({"netuid": n, **s, "pending": r["pending"], "skipped": r["skipped"],
                            **({"events_list": r["events"]} if events else {})})
    data = {"generated_at": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%d %H:%M UTC"),
            "engine_commit": os.environ.get("NEURON_DOCTOR_COMMIT"),
            "method": rca_eval.__doc__, "totals": rca_eval.summarise(all_events),
            "subnets": results}
    out.write_text(json.dumps(data, indent=1), encoding="utf-8")
    console.print(f"wrote {out}")


@app.command("rca-prospective")
def rca_prospective_cmd(
    action: str = typer.Argument(..., help="start | score"),
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="Recorded data."),
    folder: Path = typer.Option("data/rca-prospective", "--dir", help="Manifest and score."),
) -> None:
    """Root cause checked on new data only: ``start`` freezes the version, thresholds
    and each subnet's head block; ``score`` checks only drops after those blocks, and
    refuses if the rules changed since ``start``."""
    import datetime as _dt
    import os

    from . import rca_eval
    from .rca import RCA_THRESHOLDS, RCA_VERSION

    folder.mkdir(parents=True, exist_ok=True)
    manifest_path = folder / "manifest.json"
    with Store(db, read_only=True) as store:
        if action == "start":
            if manifest_path.exists():
                console.print(f"[red]{manifest_path} exists; a started test is not "
                              "restarted[/red]")
                raise typer.Exit(2)
            manifest = {
                "started_at": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%d %H:%M UTC"),
                "rca_version": RCA_VERSION, "thresholds": RCA_THRESHOLDS,
                "engine_commit": os.environ.get("NEURON_DOCTOR_COMMIT"),
                "start_blocks": {str(n): store.latest_block(n) for n in store.netuids()},
                "rule": "Only drops at blocks after each subnet's start block are scored.",
            }
            manifest_path.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
            console.print(f"wrote {manifest_path}")
            return
        if action != "score":
            console.print("[red]action must be start or score[/red]")
            raise typer.Exit(2)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest["rca_version"] != RCA_VERSION or manifest["thresholds"] != RCA_THRESHOLDS:
            console.print("[red]the root cause rules changed since start; not scoring[/red]")
            raise typer.Exit(3)
        events = []
        for key, start in manifest["start_blocks"].items():
            if start is None:
                continue
            r = rca_eval.evaluate(store, int(key))
            events += [e for e in r["events"] if e["block"] > start]
    data = {"generated_at": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%d %H:%M UTC"),
            "manifest": manifest, "totals": rca_eval.summarise(events)}
    (folder / "score.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    console.print(f"{len(events)} drops after the start blocks; wrote {folder / 'score.json'}")


@app.command("ondemand")
def ondemand_cmd(
    netuid: int = typer.Argument(..., help="Any subnet, recorded or not."),
    hotkey: str = typer.Option(None, help="A hotkey to place in the eviction line."),
    network: str = typer.Option("finney"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
) -> None:
    """On-demand diagnosis: one live snapshot of a subnet, read from the chain now.

    Unlike continuous monitoring (the collector), there is no history: no time
    until eviction, no changes over time or causes, no alerts or accuracy figures."""
    from .chain import BittensorSource, ChainError
    from .ondemand import describe

    try:
        snap = BittensorSource(network).snapshot(netuid, with_weights=True)
    except ChainError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc
    out = describe(snap, hotkey)
    if as_json:
        console.print_json(json.dumps(out))
        return
    s = out["subnet"]
    console.print(f"[bold]{out['mode']}[/bold] · subnet {netuid} at block {out['block']} "
                  f"({out['coverage']})")
    console.print(f"{s['neurons']} neurons, {'full' if s['full'] else 'not full'}, "
                  f"{s['eviction_candidates']} in the eviction line, {s['immune']} immune")
    for row in out["line"][:5]:
        console.print(f"  {row['place']}. uid {row['uid']}  {row['emission_alpha']:.4f} alpha")
    h = out.get("hotkey")
    if h and not h["registered"]:
        console.print(h["note"])
    elif h:
        where = (f"number {h['place_in_line']} of {h['eviction_candidates']} in line"
                 if h["place_in_line"] else
                 f"immune for {h['immunity_hours_left']} h"
                 + (f", then number {h['place_when_immunity_ends']} in line"
                    if h.get("place_when_immunity_ends") else ""))
        console.print(f"uid {h['uid']}: {where}")
        for f in h["findings"]:
            console.print(f"  [{f['severity']}] {f['title']}")
    console.print("Not shown from one snapshot: " + "; ".join(out["not_shown"]))


@app.command("web")
def web_cmd(
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="Recorded data (read-only)."),
    host: str = typer.Option("127.0.0.1", help="Address to listen on."),
    port: int = typer.Option(8080),
    accuracy: Path = typer.Option(None, help="Replay results JSON for the accuracy page."),
    replay: Path = typer.Option(None, help="export-replay JSON for the replay page."),
    prospective: Path = typer.Option(None, help="Folder of the prospective log."),
    ondemand: bool = typer.Option(False, help="Answer on-demand diagnosis of subnets the "
                                  "collector does not record (live chain reads, limited)."),
    heartbeat: Path = typer.Option(None, help="The collector's heartbeat file, so on-demand "
                                   "reads keep out of its way."),
    network: str = typer.Option("finney", help="Chain network for on-demand reads."),
) -> None:
    """Serve the read-only web app and JSON API."""
    import uvicorn

    from .web.api import create_app

    if not db.exists():
        console.print(f"[red]no database at {db}[/red]")
        raise typer.Exit(2)
    od = None
    if ondemand:
        from .chain import BittensorSource
        from .ondemand import OnDemand

        def recorded() -> set[int]:
            with Store(db, read_only=True) as s:
                return set(s.netuids())

        od = OnDemand(lambda: BittensorSource(network), recorded=recorded,
                      heartbeat_path=str(heartbeat) if heartbeat else None)
    app_ = create_app(str(db), accuracy_path=str(accuracy) if accuracy else None,
                      replay_path=str(replay) if replay else None,
                      prospective_path=str(prospective) if prospective else None,
                      warm_examples=True, ondemand=od)
    uvicorn.run(app_, host=host, port=port, proxy_headers=True, log_level="warning")


prospective_app = typer.Typer(help="Log eviction warnings as they happen and score them later.")
app.add_typer(prospective_app, name="prospective")


def _commit() -> str:
    import os
    import subprocess

    env = os.environ.get("NEURON_DOCTOR_COMMIT")
    if env and env != "unknown":
        return env
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except Exception:
        return "unknown"


@prospective_app.command("run")
def prospective_run(
    db: Path = typer.Option("data/neuron-doctor.sqlite", help="The collector's database."),
    out: Path = typer.Option("data/prospective", help="Folder for manifest.json and log.jsonl."),
    netuid: list[int] = typer.Option(None, help="Subnet(s); default: all in the database."),
    every: float = typer.Option(60.0, help="Seconds between looks for new snapshots."),
    once: bool = typer.Option(False, help="Process what is there and stop."),
) -> None:
    """Follow new snapshots with the engine frozen at this commit; log, never notify."""
    from .prospective import Recorder

    commit = _commit()
    if commit == "unknown":
        console.print("[red]cannot tell which commit this is; the rules must be pinned[/red]")
        raise typer.Exit(2)
    with Store(db, read_only=True) as store:
        netuids = netuid or store.netuids()
    rec = Recorder(str(db), str(out), netuids, commit)
    if once:
        rec.start()
        console.print(f"processed {rec.poll()} snapshots")
        return
    rec.run(every)


@prospective_app.command("score")
def prospective_score(
    out: Path = typer.Option("data/prospective", help="Folder with manifest.json and log.jsonl."),
    write: Path = typer.Option(None, help="Also write the score here (JSON)."),
    db: Path = typer.Option(None, help="The collector's database, to time each eviction "
                            "exactly (from the block the next neuron registered at)."),
) -> None:
    """Match the logged warnings with the evictions logged after them."""
    from .prospective import eviction_blocks_from, score

    if db is not None:
        with Store(db, read_only=True) as store:
            result = score(str(out), eviction_blocks_from(store))
    else:
        result = score(str(out))
    if write is not None:
        write.write_text(json.dumps(result), encoding="utf-8")
    console.print_json(json.dumps(result))


def main() -> None:  # pragma: no cover
    app()
