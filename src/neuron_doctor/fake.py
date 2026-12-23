"""A deterministic, offline stand-in for the chain.

``SimulatedSubnet`` plays a small subnet forward block by block using the
chain's real eviction rule (on a full subnet, a registration evicts the
non-immune neuron with the lowest emission; ties by older registration, then
lower uid). Scripted incidents (a miner going dark, a validator that stops
setting weights) make it a reproducible fixture for tests and the demo.
It is a model for testing, not a re-implementation of Yuma consensus.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from .models import BLOCK_SECONDS, NeuronRecord, SubnetSnapshot

RAO = 10**9


def _ss58(seed: int, kind: str) -> str:
    # Looks like an SS58 address (48 chars, starts with 5); not a real key.
    rnd = random.Random(f"{kind}-{seed}")
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    return "5" + "".join(rnd.choice(alphabet) for _ in range(47))


@dataclass
class _Slot:
    uid: int
    hotkey: str
    coldkey: str
    registered_at: int
    quality: float
    validator: bool = False
    stake_tao: float = 0.0
    last_update: int = 0
    dark_from: int | None = None  # miner stops answering from this block
    stale_from: int | None = None  # validator stops setting weights from this block
    dropped_by: dict[int, int] = field(default_factory=dict)  # validator uid -> from block


@dataclass
class SimulatedSubnet:
    netuid: int = 99
    max_uids: int = 32
    n_validators: int = 4
    immunity_period: int = 700
    tempo: int = 360
    start_block: int = 5_000_000
    start_time: float = 1_767_000_000.0
    registrations_every: int = 300  # blocks between new registrations
    decay_blocks: int = 0  # >0: a dark miner's scores fade over this many blocks (EMA-like)
    seed: int = 7
    owner_coldkey: str = field(default="")
    block: int = 0
    _slots: list[_Slot] = field(default_factory=list)
    _next_seed: int = 0
    _rng: random.Random = field(default_factory=random.Random)
    events: list[tuple[int, str, str]] = field(default_factory=list)  # (block, kind, hotkey)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)
        self.block = self.start_block
        self.owner_coldkey = self.owner_coldkey or _ss58(0, f"owner-{self.netuid}")
        for uid in range(self.max_uids):
            validator = uid < self.n_validators
            self._slots.append(self._new_slot(uid, self.start_block - 50_000, validator))

    # --- scripting ----------------------------------------------------------

    def _new_slot(self, uid: int, registered_at: int, validator: bool = False) -> _Slot:
        self._next_seed += 1
        s = self._next_seed + 1000 * self.netuid
        return _Slot(
            uid=uid,
            hotkey=_ss58(s, "hot"),
            coldkey=_ss58(s, "cold"),
            registered_at=registered_at,
            quality=0.0 if validator else self._rng.uniform(0.2, 1.0),
            validator=validator,
            stake_tao=self._rng.uniform(20_000, 120_000) if validator else self._rng.uniform(0, 5),
            last_update=registered_at,
        )

    def hotkey_of(self, uid: int) -> str:
        return self._slots[uid].hotkey

    def make_dark(self, uid: int, at_block: int) -> str:
        self._slots[uid].dark_from = at_block
        return self._slots[uid].hotkey

    def make_stale(self, uid: int, at_block: int) -> str:
        self._slots[uid].stale_from = at_block
        return self._slots[uid].hotkey

    def drop_weight(self, validator_uid: int, miner_uid: int, at_block: int) -> str:
        """From ``at_block`` one validator stops weighting one miner (others go on)."""
        self._slots[miner_uid].dropped_by[validator_uid] = at_block
        return self._slots[miner_uid].hotkey

    def set_quality(self, uid: int, quality: float) -> None:
        self._slots[uid].quality = quality

    # --- dynamics -----------------------------------------------------------

    def _effective_quality(self, slot: _Slot, block: int) -> float:
        if slot.validator:
            return 0.0
        if slot.dark_from is not None and block >= slot.dark_from:
            if self.decay_blocks <= 0:
                return 0.0
            return slot.quality * max(0.0, 1.0 - (block - slot.dark_from) / self.decay_blocks)
        return slot.quality

    def _incentives(self, block: int) -> dict[int, float]:
        q = {s.uid: self._effective_quality(s, block) for s in self._slots}
        total = sum(q.values()) or 1.0
        return {uid: v / total for uid, v in q.items()}

    def _immune(self, slot: _Slot, block: int) -> bool:
        return block - slot.registered_at < self.immunity_period

    def _register(self, block: int) -> None:
        incent = self._incentives(block)
        candidates = [s for s in self._slots if not s.validator and not self._immune(s, block)]
        if not candidates:
            return
        victim = min(candidates, key=lambda s: (incent[s.uid], s.registered_at, s.uid))
        self.events.append((block, "deregistered", victim.hotkey))
        new = self._new_slot(victim.uid, block)
        self._slots[victim.uid] = new
        self.events.append((block, "registered", new.hotkey))

    def advance(self, blocks: int) -> None:
        target = self.block + blocks
        next_reg = (self.block // self.registrations_every + 1) * self.registrations_every
        while next_reg <= target:
            self._register(next_reg)
            next_reg += self.registrations_every
        for s in self._slots:
            if s.validator:
                last_ok = target if s.stale_from is None else min(target, s.stale_from)
                # validators set weights roughly every 100 blocks
                s.last_update = max(s.last_update, last_ok - (last_ok % 100))
        self.block = target

    # --- output -------------------------------------------------------------

    def snapshot(self) -> SubnetSnapshot:
        block = self.block
        incent = self._incentives(block)
        validators = [s for s in self._slots if s.validator]
        total_v_stake = sum(v.stake_tao for v in validators) or 1.0
        emission_per_block = 1.0  # alpha per block to the subnet, arbitrary scale
        neurons = []
        for s in self._slots:
            if s.validator:
                share = s.stake_tao / total_v_stake
                stale = s.stale_from is not None and block >= s.stale_from
                vtrust = 0.45 if stale else 0.92
                emission = share * 0.41 * emission_per_block * self.tempo
                rec = NeuronRecord(
                    uid=s.uid, hotkey=s.hotkey, coldkey=s.coldkey, active=not stale,
                    validator_permit=True, last_update=s.last_update,
                    block_at_registration=s.registered_at, rank=0.0, trust=0.0,
                    consensus=0.0, incentive=0.0, dividends=share, pruning_score=share,
                    emission_rao=int(emission * RAO), alpha_stake_rao=int(s.stake_tao * RAO),
                    tao_stake_rao=0, total_stake_rao=int(s.stake_tao * RAO),
                    axon=f"10.0.0.{s.uid}:8091", vtrust=vtrust, w_in_count=0, w_in_share=0.0,
                )
            else:
                inc = incent[s.uid]
                emission = inc * 0.41 * emission_per_block * self.tempo
                live_validators = [
                    v for v in validators if v.stale_from is None or block < v.stale_from
                ]
                weighted = inc > 0
                rec = NeuronRecord(
                    uid=s.uid, hotkey=s.hotkey, coldkey=s.coldkey, active=True,
                    validator_permit=False, last_update=s.registered_at,
                    block_at_registration=s.registered_at, rank=inc, trust=0.9 if weighted else 0,
                    consensus=inc, incentive=inc, dividends=0.0, pruning_score=inc,
                    emission_rao=int(emission * RAO), alpha_stake_rao=int(s.stake_tao * RAO),
                    tao_stake_rao=0, total_stake_rao=int(s.stake_tao * RAO),
                    axon=None if (s.dark_from is not None and block >= s.dark_from)
                    else f"10.1.0.{s.uid}:8091",
                    vtrust=None,
                    w_in_count=len(live_validators) if weighted else 0,
                    w_in_share=(
                        sum(v.stake_tao for v in live_validators) / total_v_stake if weighted
                        else 0.0
                    ),
                )
            neurons.append(rec)
        weights: dict[int, dict[int, float]] = {}
        for v in validators:
            if v.stale_from is not None and block >= v.stale_from:
                continue
            row = {
                m.uid: incent[m.uid] for m in self._slots
                if not m.validator and incent[m.uid] > 0
                and not (v.uid in m.dropped_by and block >= m.dropped_by[v.uid])
            }
            total = sum(row.values())
            if total > 0:
                weights[v.uid] = {m: w / total for m, w in row.items()}
        return SubnetSnapshot(
            netuid=self.netuid,
            block=block,
            collected_at=self.start_time + (block - self.start_block) * BLOCK_SECONDS,
            tempo=self.tempo,
            max_uids=self.max_uids,
            num_uids=len(neurons),
            immunity_period=self.immunity_period,
            owner_hotkey=validators[0].hotkey if validators else "",
            owner_coldkey=self.owner_coldkey,
            owner_immune_limit=0,
            name=f"sim-{self.netuid}",
            source="fixture",
            hyperparams={"immunity_period": self.immunity_period, "tempo": self.tempo},
            neurons=neurons,
            weights=weights,
        )


class FakeChain:
    """ChainSource over one or more simulated subnets, advanced by ``step()``."""

    def __init__(self, subnets: list[SimulatedSubnet], fail: set[int] | None = None):
        self.subnets = {s.netuid: s for s in subnets}
        self.fail = set(fail or ())
        self.calls = 0

    def current_block(self) -> int:
        return max(s.block for s in self.subnets.values())

    def step(self, blocks: int) -> None:
        for s in self.subnets.values():
            s.advance(blocks)

    def snapshot(self, netuid: int, block: int | None = None, *, with_weights: bool = True):
        from .chain import ChainError

        self.calls += 1
        if netuid in self.fail:
            raise ChainError(f"simulated failure on netuid {netuid}")
        if netuid not in self.subnets:
            raise ChainError(f"subnet {netuid} does not exist")
        if block is not None and block != self.subnets[netuid].block:
            raise ChainError("state for that block is not available (no archive node)")
        return self.subnets[netuid].snapshot()
