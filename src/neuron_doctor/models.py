"""Plain data records shared by the collector, the store and the checks.

Everything the doctor reasons about is a :class:`SubnetSnapshot`: one subnet's
neurons and the hyperparameters that matter for diagnosis, read at one block.
The records are deliberately free of SDK types so that recorded data, test
fixtures and live chain reads all look the same to the engine.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

BLOCK_SECONDS = 12.0


@dataclass
class NeuronRecord:
    uid: int
    hotkey: str
    coldkey: str
    active: bool
    validator_permit: bool
    last_update: int
    block_at_registration: int
    rank: float
    trust: float
    consensus: float
    incentive: float
    dividends: float
    pruning_score: float
    emission_rao: int
    alpha_stake_rao: int
    tao_stake_rao: int
    total_stake_rao: int
    axon: str | None = None
    vtrust: float | None = None
    # Aggregated incoming weights from permitted validators (None if not read).
    w_in_count: int | None = None
    w_in_share: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> NeuronRecord:
        names = cls.__dataclass_fields__.keys()
        return cls(**{k: data.get(k) for k in names if k in data})


@dataclass
class SubnetSnapshot:
    netuid: int
    block: int
    collected_at: float  # unix seconds (estimated from block for backfills)
    tempo: int
    max_uids: int
    num_uids: int
    immunity_period: int
    owner_hotkey: str = ""
    owner_coldkey: str = ""
    owner_immune_limit: int = 0
    name: str = ""
    source: str = "live"  # live | backfill | fixture
    hyperparams: dict[str, Any] = field(default_factory=dict)
    neurons: list[NeuronRecord] = field(default_factory=list)
    # Weights set by permitted validators, {validator_uid: {miner_uid: fraction}}.
    # Stored in their own table; None when not read (or loaded) with the snapshot.
    weights: dict[int, dict[int, float]] | None = field(default=None, repr=False, compare=False)

    @property
    def is_full(self) -> bool:
        return self.max_uids > 0 and self.num_uids >= self.max_uids

    def by_hotkey(self, hotkey: str) -> NeuronRecord | None:
        for n in self.neurons:
            if n.hotkey == hotkey:
                return n
        return None

    def by_uid(self, uid: int) -> NeuronRecord | None:
        for n in self.neurons:
            if n.uid == uid:
                return n
        return None

    def meta_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("neurons")
        data.pop("weights", None)
        return data
