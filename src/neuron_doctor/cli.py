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
    collector = Collector(
        _source(cfg),
        store,
        netuids,
        interval_blocks=cfg.collect.interval_blocks,
        with_weights=cfg.collect.with_weights,
        heartbeat_path=cfg.heartbeat_path,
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


def main() -> None:  # pragma: no cover
    app()
