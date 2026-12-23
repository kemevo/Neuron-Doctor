"""Read-only access to the Bittensor chain.

The rest of the package only sees :class:`ChainSource`. :class:`BittensorSource`
implements it with the official ``bittensor`` SDK (an optional dependency, so
tests, replay and the demo never need a network). Nothing here signs or
submits anything: no wallet, no keys, public state only.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Protocol

from .models import NeuronRecord, SubnetSnapshot

log = logging.getLogger(__name__)

U16_MAX = 65535


class ChainError(RuntimeError):
    """Any failure to read the chain (network, decoding, missing subnet)."""


class ChainSource(Protocol):
    def current_block(self) -> int: ...

    def snapshot(
        self, netuid: int, block: int | None = None, *, with_weights: bool = True
    ) -> SubnetSnapshot: ...


def aggregate_incoming_weights(
    weights: dict[int, dict[int, float]], stake_by_uid: dict[int, float], permits: set[int]
) -> dict[int, tuple[int, float]]:
    """Per miner uid: (number of permitted validators weighting it, stake-weighted share).

    ``weights`` is ``{validator_uid: {miner_uid: fraction}}`` with rows summing
    to 1. The share is ``sum_v stake_v * w_vm / sum_v stake_v`` over permitted
    validators that set any weights, i.e. the fraction of validator stake that
    points at the miner. Validators without a permit do not count toward
    consensus and are ignored.
    """
    validators = [v for v in weights if v in permits and weights[v]]
    total = sum(max(stake_by_uid.get(v, 0.0), 0.0) for v in validators)
    out: dict[int, list[float]] = {}
    for v in validators:
        stake = max(stake_by_uid.get(v, 0.0), 0.0)
        for m, w in weights[v].items():
            if w <= 0:
                continue
            entry = out.setdefault(m, [0, 0.0])
            entry[0] += 1
            entry[1] += stake * w
    return {
        m: (int(c), (s / total) if total > 0 else 0.0) for m, (c, s) in out.items()
    }


def _first(mapping: dict[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if name in mapping and mapping[name] is not None:
            return mapping[name]
    return default


def _plain(value: Any) -> Any:
    """Make SDK values JSON friendly (Balance -> rao, dataclass-ish -> str)."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    rao = getattr(value, "rao", None)
    if isinstance(rao, int):
        return rao
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    return str(value)


def _u16_fraction(value: Any) -> float | None:
    """Chain u16 integers become 0..1 fractions; floats are taken as fractions already."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value / U16_MAX
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class BittensorSource:
    """ChainSource backed by the ``bittensor`` SDK (11.x)."""

    def __init__(
        self,
        network: str = "finney",
        *,
        fallback_endpoints: list[str] | None = None,
        archive_endpoints: list[str] | None = None,
        min_interval_s: float = 0.5,
    ):
        try:
            import bittensor as bt  # noqa: PLC0415 (optional dependency)
        except ImportError as exc:  # pragma: no cover - exercised only without the extra
            raise ChainError(
                "the chain reader needs the 'chain' extra: pip install 'neuron-doctor[chain]'"
            ) from exc
        self._bt = bt
        self._client = bt.Subtensor(
            network,
            fallback_endpoints=fallback_endpoints or None,
            archive_endpoints=archive_endpoints or None,
        )
        self._min_interval = min_interval_s
        self._last_call = 0.0

    def _pace(self) -> None:
        # Be polite to public RPC nodes: at most one heavy read per min_interval.
        wait = self._min_interval - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def current_block(self) -> int:
        try:
            return int(self._client.block)
        except Exception as exc:  # noqa: BLE001
            raise ChainError(f"could not read the current block: {exc}") from exc

    def netuids(self) -> list[int]:
        try:
            return sorted(int(s.netuid) for s in self._client.subnets.all())
        except Exception as exc:  # noqa: BLE001
            raise ChainError(f"could not list subnets: {exc}") from exc

    def raw_shape(self, netuid: int) -> dict[str, Any]:
        """Field names the live runtime returns (to check the adapter against the chain)."""
        view = self._client.at()
        graph = view.subnets.metagraph(netuid, commitments=False)
        hyper = view.subnets.subnet_hyperparameters(netuid) or {}
        return {
            "block": view.block,
            "graph_keys": sorted((getattr(graph, "raw", {}) or {}).keys()),
            "hyperparams": _plain(dict(hyper)),
        }

    def snapshot(
        self, netuid: int, block: int | None = None, *, with_weights: bool = True
    ) -> SubnetSnapshot:
        try:
            view = self._client.at(block)
            self._pace()
            graph = view.subnets.metagraph(netuid, commitments=False)
            if graph is None:
                raise ChainError(f"subnet {netuid} does not exist at block {view.block}")
            self._pace()
            hyper = view.subnets.subnet_hyperparameters(netuid) or {}
            # VTrust is not in the metagraph runtime record; the lite neuron
            # listing carries it as ``validator_trust`` (u16).
            self._pace()
            vtrust = {
                int(x.uid): x.raw.get("validator_trust")
                for x in (view.neurons.neurons(netuid) or [])
            }
            weights: dict[int, dict[int, float]] = {}
            if with_weights:
                self._pace()
                weights = view.weights.weights(netuid) or {}
        except ChainError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ChainError(f"reading subnet {netuid} failed: {exc}") from exc
        return build_snapshot(graph, hyper, weights, collected_at=time.time(), vtrust=vtrust)


def build_snapshot(
    graph: Any,
    hyper: dict[str, Any],
    weights: dict[int, dict[int, float]],
    *,
    collected_at: float,
    source: str = "live",
    vtrust: dict[int, Any] | None = None,
) -> SubnetSnapshot:
    """Convert an SDK ``Metagraph`` (plus hyperparameters and weights) to a snapshot."""
    raw = getattr(graph, "raw", {}) or {}
    vtrust_col = list(raw.get("validator_trust") or [])
    vtrust = vtrust or {}
    hyper = _plain(dict(hyper))

    stake_by_uid = {n.uid: float(n.total_stake.rao) for n in graph.neurons}
    permits = {n.uid for n in graph.neurons if n.validator_permit}
    incoming = aggregate_incoming_weights(weights, stake_by_uid, permits) if weights else {}

    neurons = []
    for n in graph.neurons:
        w_count, w_share = incoming.get(n.uid, (0, 0.0)) if weights else (None, None)
        neurons.append(
            NeuronRecord(
                uid=int(n.uid),
                hotkey=str(n.hotkey),
                coldkey=str(n.coldkey),
                active=bool(n.active),
                validator_permit=bool(n.validator_permit),
                last_update=int(n.last_update),
                block_at_registration=int(n.block_at_registration),
                rank=float(n.rank),
                trust=float(n.trust),
                consensus=float(n.consensus),
                incentive=float(n.incentive),
                dividends=float(n.dividends),
                pruning_score=float(n.pruning_score),
                emission_rao=int(n.emission.rao),
                alpha_stake_rao=int(n.alpha_stake.rao),
                tao_stake_rao=int(n.tao_stake.rao),
                total_stake_rao=int(n.total_stake.rao),
                axon=n.axon,
                vtrust=_u16_fraction(
                    vtrust.get(n.uid, vtrust_col[n.uid] if n.uid < len(vtrust_col) else None)
                ),
                w_in_count=w_count,
                w_in_share=w_share,
            )
        )

    immunity = int(_first(hyper, "immunity_period", default=0) or 0)
    owner_limit = int(
        _first(
            hyper,
            "owner_immune_neuron_limit",
            "immune_owner_uids_limit",
            "immune_owner_uid_limit",
            default=0,
        )
        or 0
    )
    max_uids = int(graph.max_uids or _first(hyper, "max_allowed_uids", "max_uids", default=0) or 0)
    return SubnetSnapshot(
        netuid=int(graph.netuid),
        block=int(graph.block),
        collected_at=collected_at,
        tempo=int(graph.tempo),
        max_uids=max_uids,
        num_uids=int(graph.num_uids or len(neurons)),
        immunity_period=immunity,
        owner_hotkey=str(graph.owner_hotkey or ""),
        owner_coldkey=str(graph.owner_coldkey or ""),
        owner_immune_limit=owner_limit,
        name=str(graph.name or ""),
        source=source,
        hyperparams=hyper,
        neurons=neurons,
        weights={
            int(v): {int(m): float(w) for m, w in row.items() if w > 0}
            for v, row in weights.items()
            if v in permits and row
        } if weights else None,
    )
