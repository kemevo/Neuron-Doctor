"""The SDK adapter, tested against SDK-shaped stand-ins (no network)."""

from dataclasses import dataclass, field

from neuron_doctor.chain import aggregate_incoming_weights, build_snapshot


@dataclass
class Bal:
    rao: int


@dataclass
class N:
    uid: int
    hotkey: str
    validator_permit: bool = False
    total: int = 0
    coldkey: str = "5cold"
    active: bool = True
    last_update: int = 90
    block_at_registration: int = 10
    rank: float = 0.0
    trust: float = 0.0
    consensus: float = 0.0
    incentive: float = 0.0
    dividends: float = 0.0
    pruning_score: float = 0.0
    axon: str | None = "1.2.3.4:8091"

    @property
    def emission(self):
        return Bal(5)

    @property
    def alpha_stake(self):
        return Bal(self.total)

    @property
    def tao_stake(self):
        return Bal(0)

    @property
    def total_stake(self):
        return Bal(self.total)


@dataclass
class G:
    neurons: list
    netuid: int = 5
    block: int = 100
    tempo: int = 360
    max_uids: int = 4
    num_uids: int = 4
    owner_hotkey: str = "5owner"
    owner_coldkey: str = "5ownercold"
    name: str = "test"
    raw: dict = field(default_factory=dict)


def test_aggregate_incoming_weights_is_stake_weighted():
    weights = {0: {2: 0.5, 3: 0.5}, 1: {2: 1.0}, 3: {2: 1.0}}  # uid 3 has no permit
    stakes = {0: 300.0, 1: 100.0, 3: 1_000_000.0}
    agg = aggregate_incoming_weights(weights, stakes, permits={0, 1})
    assert agg[2] == (2, (300 * 0.5 + 100 * 1.0) / 400)
    assert agg[3] == (1, (300 * 0.5) / 400)


def test_build_snapshot_maps_fields_and_weights():
    graph = G(
        neurons=[
            N(0, "5v0", validator_permit=True, total=300),
            N(1, "5v1", validator_permit=True, total=100),
            N(2, "5m2", incentive=0.7),
            N(3, "5m3", incentive=0.0, axon=None),
        ],
        raw={"validator_trust": [65535, 32767, 0, 0]},
    )
    hyper = {"immunity_period": 5000, "owner_immune_neuron_limit": 1, "tempo": 360}
    weights = {0: {2: 1.0}, 1: {2: 1.0}}
    snap = build_snapshot(graph, hyper, weights, collected_at=1.0)
    assert snap.immunity_period == 5000 and snap.owner_immune_limit == 1
    assert snap.is_full
    assert snap.by_uid(0).vtrust == 1.0
    assert abs(snap.by_uid(1).vtrust - 0.5) < 1e-4
    assert snap.by_uid(2).w_in_count == 2 and snap.by_uid(2).w_in_share == 1.0
    assert snap.by_uid(3).w_in_count == 0 and snap.by_uid(3).axon is None


def test_build_snapshot_without_weights_leaves_them_unknown():
    graph = G(neurons=[N(0, "5a")], max_uids=0, num_uids=1)
    snap = build_snapshot(graph, {}, {}, collected_at=1.0)
    assert snap.by_uid(0).w_in_count is None
    assert snap.by_uid(0).vtrust is None
    assert not snap.is_full


def test_vtrust_from_lite_neurons_wins():
    graph = G(neurons=[N(0, "5v0", validator_permit=True, total=1)], num_uids=1)
    snap = build_snapshot(graph, {}, {}, collected_at=1.0, vtrust={0: 65535})
    assert snap.by_uid(0).vtrust == 1.0
