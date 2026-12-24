"""YAML configuration: what to collect, which hotkeys to watch, where to alert."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class ConfigError(ValueError):
    pass


@dataclass
class WatchTarget:
    netuid: int
    hotkey: str
    label: str = ""
    role: str = "auto"  # auto | miner | validator

    @property
    def name(self) -> str:
        return self.label or f"{self.hotkey[:8]}…@{self.netuid}"


@dataclass
class TelegramConfig:
    enabled: bool = False
    token_env: str = "NEURON_DOCTOR_TELEGRAM_TOKEN"
    chat_id_env: str = "NEURON_DOCTOR_TELEGRAM_CHAT_ID"
    # Also send early (preliminary) eviction warnings: the first risky reading,
    # before the second one confirms it. Off by default; they show on the web.
    preliminary_warnings: bool = False

    def token(self) -> str | None:
        return os.environ.get(self.token_env) or None

    def chat_id(self) -> str | None:
        return os.environ.get(self.chat_id_env) or None


@dataclass
class CollectConfig:
    netuids: list[int] = field(default_factory=list)
    interval_blocks: int = 100  # ~20 minutes at 12 s blocks
    with_weights: bool = True
    min_request_interval_s: float = 0.5


@dataclass
class MetricsConfig:
    enabled: bool = False
    port: int = 9108
    addr: str = "0.0.0.0"


@dataclass
class Config:
    network: str = "finney"
    fallback_endpoints: list[str] = field(default_factory=list)
    archive_endpoints: list[str] = field(default_factory=list)
    db_path: str = "data/neuron-doctor.sqlite"
    heartbeat_path: str = "data/heartbeat.json"
    collect: CollectConfig = field(default_factory=CollectConfig)
    watch: list[WatchTarget] = field(default_factory=list)
    telegram: TelegramConfig = field(default_factory=TelegramConfig)
    metrics: MetricsConfig = field(default_factory=MetricsConfig)

    @property
    def all_netuids(self) -> list[int]:
        return sorted(set(self.collect.netuids) | {w.netuid for w in self.watch})


def _int_list(value: Any, what: str) -> list[int]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ConfigError(f"{what} must be a list of integers")
    try:
        return [int(v) for v in value]
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{what} must be a list of integers") from exc


def parse_config(data: dict[str, Any] | None) -> Config:
    data = data or {}
    if not isinstance(data, dict):
        raise ConfigError("config must be a mapping")
    collect_raw = data.get("collect") or {}
    collect = CollectConfig(
        netuids=_int_list(collect_raw.get("netuids"), "collect.netuids"),
        interval_blocks=int(collect_raw.get("interval_blocks", 100)),
        with_weights=bool(collect_raw.get("with_weights", True)),
        min_request_interval_s=float(collect_raw.get("min_request_interval_s", 0.5)),
    )
    if collect.interval_blocks < 10:
        raise ConfigError("collect.interval_blocks must be at least 10 (be kind to public nodes)")

    watch = []
    for i, item in enumerate(data.get("watch") or []):
        if not isinstance(item, dict) or "netuid" not in item or "hotkey" not in item:
            raise ConfigError(f"watch[{i}] needs netuid and hotkey")
        role = str(item.get("role", "auto"))
        if role not in {"auto", "miner", "validator"}:
            raise ConfigError(f"watch[{i}].role must be auto, miner or validator")
        hotkey = str(item["hotkey"]).strip()
        if not hotkey.startswith("5") or len(hotkey) < 46:
            raise ConfigError(f"watch[{i}].hotkey does not look like an SS58 address")
        watch.append(
            WatchTarget(
                netuid=int(item["netuid"]),
                hotkey=hotkey,
                label=str(item.get("label", "")),
                role=role,
            )
        )

    tg_raw = data.get("telegram") or {}
    telegram = TelegramConfig(
        enabled=bool(tg_raw.get("enabled", False)),
        token_env=str(tg_raw.get("token_env", "NEURON_DOCTOR_TELEGRAM_TOKEN")),
        chat_id_env=str(tg_raw.get("chat_id_env", "NEURON_DOCTOR_TELEGRAM_CHAT_ID")),
        preliminary_warnings=bool(tg_raw.get("preliminary_warnings", False)),
    )
    if "token" in tg_raw:
        raise ConfigError(
            "do not put the Telegram token in the config file; set it in the "
            f"environment variable {telegram.token_env} instead"
        )

    m_raw = data.get("metrics") or {}
    metrics = MetricsConfig(
        enabled=bool(m_raw.get("enabled", False)),
        port=int(m_raw.get("port", 9108)),
        addr=str(m_raw.get("addr", "0.0.0.0")),
    )

    return Config(
        network=str(data.get("network", "finney")),
        fallback_endpoints=[str(e) for e in data.get("fallback_endpoints") or []],
        archive_endpoints=[str(e) for e in data.get("archive_endpoints") or []],
        db_path=str(data.get("db_path", "data/neuron-doctor.sqlite")),
        heartbeat_path=str(data.get("heartbeat_path", "data/heartbeat.json")),
        collect=collect,
        watch=watch,
        telegram=telegram,
        metrics=metrics,
    )


def load_config(path: str | Path) -> Config:
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"config file not found: {path}")
    with path.open(encoding="utf-8") as fh:
        return parse_config(yaml.safe_load(fh))
