"""SQLite storage for subnet snapshots.

One row per (netuid, block) in ``snapshots`` and one row per neuron in
``neurons``. The same file feeds live checks, the incident timeline, replay and
the packaged demo dataset, so all of them see identical data.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from array import array
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .models import NeuronRecord, SubnetSnapshot

SCHEMA_VERSION = 1

_NEURON_COLUMNS = [
    "uid",
    "hotkey",
    "coldkey",
    "active",
    "validator_permit",
    "last_update",
    "block_at_registration",
    "rank",
    "trust",
    "consensus",
    "incentive",
    "dividends",
    "pruning_score",
    "emission_rao",
    "alpha_stake_rao",
    "tao_stake_rao",
    "total_stake_rao",
    "axon",
    "vtrust",
    "w_in_count",
    "w_in_share",
]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY,
    netuid INTEGER NOT NULL,
    block INTEGER NOT NULL,
    collected_at REAL NOT NULL,
    source TEXT NOT NULL,
    meta_json TEXT NOT NULL,
    UNIQUE (netuid, block)
);
CREATE TABLE IF NOT EXISTS neurons (
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id) ON DELETE CASCADE,
    uid INTEGER NOT NULL,
    hotkey TEXT NOT NULL,
    coldkey TEXT NOT NULL,
    active INTEGER NOT NULL,
    validator_permit INTEGER NOT NULL,
    last_update INTEGER NOT NULL,
    block_at_registration INTEGER NOT NULL,
    rank REAL NOT NULL,
    trust REAL NOT NULL,
    consensus REAL NOT NULL,
    incentive REAL NOT NULL,
    dividends REAL NOT NULL,
    pruning_score REAL NOT NULL,
    emission_rao INTEGER NOT NULL,
    alpha_stake_rao INTEGER NOT NULL,
    tao_stake_rao INTEGER NOT NULL,
    total_stake_rao INTEGER NOT NULL,
    axon TEXT,
    vtrust REAL,
    w_in_count INTEGER,
    w_in_share REAL,
    PRIMARY KEY (snapshot_id, uid)
);
CREATE INDEX IF NOT EXISTS idx_neurons_hotkey ON neurons(hotkey);
CREATE INDEX IF NOT EXISTS idx_snapshots_netuid_block ON snapshots(netuid, block);
CREATE TABLE IF NOT EXISTS weights (
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id) ON DELETE CASCADE,
    validator_uid INTEGER NOT NULL,
    validator_hotkey TEXT NOT NULL,
    data BLOB NOT NULL,
    PRIMARY KEY (snapshot_id, validator_uid)
);
CREATE TABLE IF NOT EXISTS collector_runs (
    id INTEGER PRIMARY KEY,
    netuid INTEGER NOT NULL,
    started_at REAL NOT NULL,
    finished_at REAL NOT NULL,
    ok INTEGER NOT NULL,
    block INTEGER,
    error TEXT
);
"""

_NEURON_FIELDS = ", ".join(_NEURON_COLUMNS)
_NEURON_PLACEHOLDERS = ", ".join("?" for _ in _NEURON_COLUMNS)


class Store:
    CACHE_SIZE = 256  # decoded snapshots kept in memory (they never change once saved)

    def __init__(self, path: str | Path, *, read_only: bool = False):
        self.path = str(path)
        self.read_only = read_only
        self._cache: dict[tuple[int, int], SubnetSnapshot] = {}
        if read_only:
            # Readers (web API, MCP) never write: open the file in read-only mode.
            uri = Path(self.path).resolve().as_uri() + "?mode=ro"
            self._conn = sqlite3.connect(uri, uri=True, timeout=30, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            return
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, timeout=30)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self._conn
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    # --- writes -------------------------------------------------------------

    def save(self, snap: SubnetSnapshot) -> bool:
        """Insert a snapshot. Returns False if that (netuid, block) already exists."""
        with self._tx() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO snapshots(netuid, block, collected_at, source, meta_json) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    snap.netuid,
                    snap.block,
                    snap.collected_at,
                    snap.source,
                    json.dumps(snap.meta_dict(), sort_keys=True, default=str),
                ),
            )
            if cur.rowcount == 0:
                return False
            snapshot_id = cur.lastrowid
            rows = []
            for n in snap.neurons:
                d = n.to_dict()
                rows.append(
                    (snapshot_id, *[_to_sql(d[c]) for c in _NEURON_COLUMNS])
                )
            conn.executemany(
                f"INSERT INTO neurons(snapshot_id, {_NEURON_FIELDS}) "
                f"VALUES (?, {_NEURON_PLACEHOLDERS})",
                rows,
            )
            if snap.weights:
                hotkeys = {n.uid: n.hotkey for n in snap.neurons}
                conn.executemany(
                    "INSERT INTO weights(snapshot_id, validator_uid, validator_hotkey, data) "
                    "VALUES (?, ?, ?, ?)",
                    [
                        (snapshot_id, v, hotkeys.get(v, ""), pack_weights(row))
                        for v, row in sorted(snap.weights.items())
                    ],
                )
        return True

    def load_weights(self, netuid: int, block: int) -> dict[str, tuple[int, dict[int, float]]]:
        """Weights at one snapshot: ``{validator_hotkey: (validator_uid, {miner_uid: w})}``.

        Empty when the snapshot was saved without weights.
        """
        rows = self._conn.execute(
            "SELECT w.validator_uid, w.validator_hotkey, w.data FROM weights w "
            "JOIN snapshots s ON s.id = w.snapshot_id WHERE s.netuid = ? AND s.block = ?",
            (netuid, block),
        )
        return {r[1]: (r[0], unpack_weights(r[2])) for r in rows}

    def weight_blocks(self, netuid: int, start: int | None = None, end: int | None = None
                      ) -> list[int]:
        """Blocks of the snapshots that have weights stored."""
        sql = ("SELECT DISTINCT s.block FROM snapshots s JOIN weights w ON w.snapshot_id = s.id "
               "WHERE s.netuid = ?")
        args: list = [netuid]
        if start is not None:
            sql += " AND s.block >= ?"
            args.append(start)
        if end is not None:
            sql += " AND s.block <= ?"
            args.append(end)
        return [r[0] for r in self._conn.execute(sql + " ORDER BY s.block", args)]

    def record_run(
        self, netuid: int, started_at: float, ok: bool, block: int | None, error: str | None
    ) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO collector_runs(netuid, started_at, finished_at, ok, block, error) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (netuid, started_at, time.time(), int(ok), block, error),
            )

    # --- reads --------------------------------------------------------------

    def netuids(self) -> list[int]:
        rows = self._conn.execute("SELECT DISTINCT netuid FROM snapshots ORDER BY netuid")
        return [r[0] for r in rows]

    def blocks(self, netuid: int, start: int | None = None, end: int | None = None) -> list[int]:
        sql = "SELECT block FROM snapshots WHERE netuid = ?"
        args: list = [netuid]
        if start is not None:
            sql += " AND block >= ?"
            args.append(start)
        if end is not None:
            sql += " AND block <= ?"
            args.append(end)
        sql += " ORDER BY block"
        return [r[0] for r in self._conn.execute(sql, args)]

    def load(self, netuid: int, block: int) -> SubnetSnapshot | None:
        key = (netuid, block)
        if key in self._cache:
            return self._cache[key]
        row = self._conn.execute(
            "SELECT id, meta_json FROM snapshots WHERE netuid = ? AND block = ?", (netuid, block)
        ).fetchone()
        if row is None:
            return None
        snap = self._build(row["id"], row["meta_json"])
        if len(self._cache) >= self.CACHE_SIZE:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = snap
        return snap

    def sample(
        self, netuid: int, start: int, end: int, step_blocks: int, *, last: int = 2
    ) -> list[SubnetSnapshot]:
        """About one snapshot per ``step_blocks`` in [start, end], plus the newest ``last``.

        Enough history for baselines without decoding every snapshot.
        """
        blocks = self.blocks(netuid, start, end)
        picked, next_at = [], None
        for b in blocks:
            if next_at is None or b >= next_at:
                picked.append(b)
                next_at = b + step_blocks
        picked = sorted(set(picked) | set(blocks[-last:]))
        return [s for s in (self.load(netuid, b) for b in picked) if s is not None]

    def registrations_per_day(self, netuid: int, head: int, window_days: float = 3.0) -> float:
        """Same measure as ``risk.registrations_per_day``, computed in SQL."""
        bpd = 7200
        window = int(window_days * bpd)
        first = self._conn.execute(
            "SELECT MIN(block) FROM snapshots WHERE netuid = ? AND block >= ? AND block <= ?",
            (netuid, head - window, head),
        ).fetchone()[0]
        if first is None:
            return 0.0
        start = max(head - window, first)
        if start >= head:
            start = head - window
        n = self._conn.execute(
            "SELECT COUNT(*) FROM (SELECT DISTINCT n.uid, n.block_at_registration "
            "FROM neurons n JOIN snapshots s ON s.id = n.snapshot_id "
            "WHERE s.netuid = ? AND s.block >= ? AND s.block <= ? "
            "AND n.block_at_registration > ? AND n.block_at_registration <= ?)",
            (netuid, start, head, start, head),
        ).fetchone()[0]
        return n * bpd / (head - start)

    def snapshot_times(self, netuid: int) -> list[tuple[int, float]]:
        """(block, collected_at) of every snapshot of a subnet, oldest first."""
        return [tuple(r) for r in self._conn.execute(
            "SELECT block, collected_at FROM snapshots WHERE netuid = ? ORDER BY block",
            (netuid,))]

    def registrations(self, netuid: int, start: int, end: int) -> list[tuple[str, int]]:
        """Each registration seen in a snapshot, once: (hotkey, block_at_registration),
        for registration blocks in (start, end]."""
        return [tuple(r) for r in self._conn.execute(
            "SELECT DISTINCT n.hotkey, n.block_at_registration FROM neurons n "
            "JOIN snapshots s ON s.id = n.snapshot_id WHERE s.netuid = ? "
            "AND n.block_at_registration > ? AND n.block_at_registration <= ? "
            "ORDER BY n.block_at_registration", (netuid, start, end))]

    def last_seen(self, netuid: int, hotkey: str, at_or_before: int) -> tuple[int, int] | None:
        """Last snapshot block with ``hotkey`` registered, and the next snapshot block."""
        seen = self._conn.execute(
            "SELECT MAX(s.block) FROM neurons n JOIN snapshots s ON s.id = n.snapshot_id "
            "WHERE s.netuid = ? AND n.hotkey = ? AND s.block <= ?",
            (netuid, hotkey, at_or_before)).fetchone()[0]
        if seen is None:
            return None
        nxt = self._conn.execute(
            "SELECT MIN(block) FROM snapshots WHERE netuid = ? AND block > ?",
            (netuid, seen)).fetchone()[0]
        return seen, nxt

    def latest_block(self, netuid: int) -> int | None:
        return self._conn.execute(
            "SELECT MAX(block) FROM snapshots WHERE netuid = ?", (netuid,)
        ).fetchone()[0]

    def latest(self, netuid: int, at_or_before: int | None = None) -> SubnetSnapshot | None:
        sql = "SELECT id, meta_json FROM snapshots WHERE netuid = ?"
        args: list = [netuid]
        if at_or_before is not None:
            sql += " AND block <= ?"
            args.append(at_or_before)
        sql += " ORDER BY block DESC LIMIT 1"
        row = self._conn.execute(sql, args).fetchone()
        if row is None:
            return None
        return self._build(row["id"], row["meta_json"])

    def timeline_snapshots(
        self, netuid: int, hotkey: str, start: int, end: int
    ) -> tuple[list[SubnetSnapshot], dict[int, tuple[int | None, int]]]:
        """What the timeline needs for one hotkey, in one query.

        Returns every snapshot in [start, end] holding only that hotkey's
        neuron (or none when it is not registered), and the hotkey's place in
        the eviction line at each block as ``{block: (place, candidates)}``.
        The place is worked out on plain tuples with the same rule as
        ``risk.eviction_order``, so no other neuron objects are built.
        """
        cur = self._conn.cursor()
        cur.row_factory = None  # plain tuples: much cheaper than sqlite3.Row here
        metas = dict(cur.execute(
            "SELECT id, meta_json FROM snapshots WHERE netuid = ? AND block >= ? AND block <= ?",
            (netuid, start, end),
        ).fetchall())
        rows = cur.execute(
            "SELECT s.id, NULL, n.uid, n.hotkey, n.coldkey, n.validator_permit, "
            "n.block_at_registration, n.incentive, n.emission_rao, n.axon, n.w_in_count "
            "FROM snapshots s JOIN neurons n ON n.snapshot_id = s.id "
            "WHERE s.netuid = ? AND s.block >= ? AND s.block <= ? ORDER BY s.block",
            (netuid, start, end),
        )
        snaps: list[SubnetSnapshot] = []
        places: dict[int, tuple[int | None, int]] = {}
        group: list = []
        meta: dict | None = None
        current = None

        def close():
            if meta is None:
                return
            snap = SubnetSnapshot(**{**meta, "neurons": []})
            me = next((r for r in group if r[3] == hotkey), None)
            if me is not None:
                snap.neurons = [NeuronRecord(
                    me[2], me[3], me[4], True, bool(me[5]), 0, me[6], 0.0, 0.0, 0.0, me[7],
                    0.0, 0.0, me[8], 0, 0, 0, me[9], None, me[10], None)]
                if snap.is_full:
                    places[snap.block] = _place_in_line(snap, group, me[2])
            # num_uids comes from the snapshot's meta, so is_full is unchanged.
            snaps.append(snap)

        for r in rows:
            if r[0] != current:
                close()
                current, meta, group = r[0], json.loads(metas[r[0]]), []
                meta.pop("neurons", None)
            group.append(r)
        close()
        return snaps, places

    def newest_snapshot_id(self) -> int:
        """Id of the newest snapshot saved (0 when empty); changes with every save."""
        row = self._conn.execute("SELECT MAX(id) FROM snapshots").fetchone()
        return int(row[0] or 0)

    def timeline_snapshots_cached(
        self, netuid: int, hotkey: str, start: int, end: int, cache: LineCache
    ) -> tuple[list[SubnetSnapshot], dict[int, tuple[int | None, int]]]:
        """Same answer as ``timeline_snapshots``, using ``cache`` for each snapshot's
        subnet fields and eviction line, so only this hotkey's rows are read here.

        A snapshot not yet in the cache is read once (five columns of its neurons)
        and stays there for every later hotkey. The cache is per process.
        """
        cur = self._conn.cursor()
        cur.row_factory = None
        ids = cur.execute(
            "SELECT id, block FROM snapshots WHERE netuid = ? AND block >= ? AND block <= ? "
            "ORDER BY block", (netuid, start, end)).fetchall()
        cache.fill(self, netuid, [i for i, _ in ids])
        mine = {r[0]: r for r in cur.execute(
            "SELECT n.snapshot_id, NULL, n.uid, n.hotkey, n.coldkey, n.validator_permit, "
            "n.block_at_registration, n.incentive, n.emission_rao, n.axon, n.w_in_count "
            "FROM neurons n JOIN snapshots s ON s.id = n.snapshot_id "
            "WHERE n.hotkey = ? AND s.netuid = ? AND s.block >= ? AND s.block <= ?",
            (hotkey, netuid, start, end))}
        snaps: list[SubnetSnapshot] = []
        places: dict[int, tuple[int | None, int]] = {}
        for sid, _block in ids:
            meta, line = cache.get(sid)
            snap = SubnetSnapshot(**{**meta, "neurons": []})
            me = mine.get(sid)
            if me is not None:
                snap.neurons = [NeuronRecord(
                    me[2], me[3], me[4], True, bool(me[5]), 0, me[6], 0.0, 0.0, 0.0, me[7],
                    0.0, 0.0, me[8], 0, 0, 0, me[9], None, me[10], None)]
                if snap.is_full and line is not None:
                    by_uid, free = line
                    place = by_uid[me[2]] if me[2] < len(by_uid) else 0
                    places[snap.block] = (place or None, free)
            snaps.append(snap)
        return snaps, places

    def meta_snapshots(self, netuid: int, start: int, end: int) -> list[SubnetSnapshot]:
        """Snapshots in [start, end] with their subnet-level fields only (no neurons)."""
        out = []
        for (meta_json,) in self._conn.execute(
            "SELECT meta_json FROM snapshots WHERE netuid = ? AND block >= ? AND block <= ? "
            "ORDER BY block", (netuid, start, end),
        ):
            meta = json.loads(meta_json)
            meta.pop("neurons", None)
            out.append(SubnetSnapshot(**{**meta, "neurons": []}))
        return out

    def iter_snapshots(
        self, netuid: int, start: int | None = None, end: int | None = None
    ) -> Iterator[SubnetSnapshot]:
        for block in self.blocks(netuid, start, end):
            snap = self.load(netuid, block)
            if snap is not None:
                yield snap

    def hotkey_history(self, netuid: int, hotkey: str) -> list[tuple[int, NeuronRecord]]:
        """(block, record) for every snapshot in which ``hotkey`` was registered."""
        rows = self._conn.execute(
            f"SELECT s.block, {', '.join('n.' + c for c in _NEURON_COLUMNS)} "
            "FROM neurons n JOIN snapshots s ON s.id = n.snapshot_id "
            "WHERE s.netuid = ? AND n.hotkey = ? ORDER BY s.block",
            (netuid, hotkey),
        )
        out = []
        for r in rows:
            data = {c: r[c] for c in _NEURON_COLUMNS}
            out.append((r["block"], _neuron_from_row(data)))
        return out

    def last_run(self) -> dict | None:
        row = self._conn.execute(
            "SELECT * FROM collector_runs ORDER BY finished_at DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    def stats(self) -> dict:
        snaps = self._conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
        neurons = self._conn.execute("SELECT COUNT(*) FROM neurons").fetchone()[0]
        per = {}
        for r in self._conn.execute(
            "SELECT netuid, COUNT(*) c, MIN(block) lo, MAX(block) hi FROM snapshots GROUP BY netuid"
        ):
            per[r["netuid"]] = {"snapshots": r["c"], "first_block": r["lo"], "last_block": r["hi"]}
        return {"snapshots": snaps, "neuron_rows": neurons, "subnets": per}

    # --- helpers ------------------------------------------------------------

    def _build(self, snapshot_id: int, meta_json: str) -> SubnetSnapshot:
        meta = json.loads(meta_json)
        rows = self._conn.execute(
            f"SELECT {_NEURON_FIELDS} FROM neurons WHERE snapshot_id = ? ORDER BY uid",
            (snapshot_id,),
        )
        neurons = [_neuron_from_row({c: r[c] for c in _NEURON_COLUMNS}) for r in rows]
        meta["neurons"] = []
        snap = SubnetSnapshot(**meta)
        snap.neurons = neurons
        return snap


class LineCache:
    """Each snapshot's subnet fields and every UID's place in the eviction line,
    worked out once per snapshot and shared by all requests in this process.

    A place is kept as a 16-bit number per UID (0 = not in the line), so a week of
    eight subnets takes a few megabytes. Snapshots older than ``keep_blocks`` behind
    the newest one seen are dropped.
    """

    def __init__(self, keep_blocks: int = int(8 * 86400 / 12)) -> None:
        self._lock = threading.Lock()
        self._items: dict[int, tuple[int, int, dict, tuple[array, int] | None]] = {}
        self._newest: dict[int, int] = {}
        self.keep_blocks = keep_blocks

    def get(self, snapshot_id: int) -> tuple[dict, tuple[array, int] | None]:
        _netuid, _block, meta, line = self._items[snapshot_id]
        return meta, line

    def __len__(self) -> int:
        return len(self._items)

    def fill(self, store: Store, netuid: int, snapshot_ids: list[int]) -> int:
        """Read the snapshots in ``snapshot_ids`` that are not cached yet. Returns how many."""
        with self._lock:
            missing = [i for i in snapshot_ids if i not in self._items]
        if not missing:
            return 0
        cur = store._conn.cursor()
        cur.row_factory = None
        added: dict[int, tuple[int, int, dict, tuple[array, int] | None]] = {}
        for k in range(0, len(missing), 400):
            chunk = missing[k:k + 400]
            marks = ",".join("?" * len(chunk))
            metas = {}
            for sid, block, meta_json in cur.execute(
                    f"SELECT id, block, meta_json FROM snapshots WHERE id IN ({marks})", chunk):
                meta = json.loads(meta_json)
                meta.pop("neurons", None)
                metas[sid] = (block, meta)
            groups: dict[int, list] = {sid: [] for sid in metas}
            # Same tuple layout as timeline_snapshots, so _line_of matches _place_in_line.
            for r in cur.execute(
                    "SELECT snapshot_id, NULL, uid, hotkey, coldkey, NULL, block_at_registration, "
                    f"NULL, emission_rao FROM neurons WHERE snapshot_id IN ({marks})", chunk):
                groups[r[0]].append(r)
            for sid, (block, meta) in metas.items():
                snap = SubnetSnapshot(**{**meta, "neurons": []})
                line = _line_of(snap, groups[sid]) if snap.is_full and groups[sid] else None
                added[sid] = (netuid, block, meta, line)
        with self._lock:
            self._items.update(added)
            newest = max([self._newest.get(netuid, 0)] + [v[1] for v in added.values()])
            self._newest[netuid] = newest
            old = [i for i, v in self._items.items()
                   if v[0] == netuid and v[1] < newest - self.keep_blocks]
            for i in old:
                del self._items[i]
        return len(added)


def _line_of(snap: SubnetSnapshot, group: list) -> tuple[array, int]:
    """Every UID's place from ``_place_in_line``, computed in one pass:
    (place by UID with 0 for UIDs outside the line, size of the line)."""
    protected: set[int] = set()
    owner = next((r for r in group if snap.owner_hotkey and r[3] == snap.owner_hotkey), None)
    if owner is not None:
        protected.add(owner[2])
    limit = max(snap.owner_immune_limit, 0)
    if limit and snap.owner_coldkey:
        mine = sorted((r for r in group if r[4] == snap.owner_coldkey and r[2] not in protected),
                      key=lambda r: -r[8])
        for r in mine[: max(0, limit - len(protected))]:
            protected.add(r[2])
    pool = [r for r in group if r[2] not in protected]
    free = [r for r in pool
            if max(0, snap.immunity_period - (snap.block - r[6])) == 0] or pool
    by_uid = array("H", [0]) * (max((r[2] for r in group), default=0) + 1)
    for place, r in enumerate(sorted(free, key=lambda r: (r[8], r[6], r[2])), start=1):
        by_uid[r[2]] = min(place, 65535)
    return by_uid, len(free)


def _place_in_line(snap: SubnetSnapshot, group: list, uid: int) -> tuple[int | None, int]:
    """``risk.eviction_order`` on tuples (uid, hotkey, coldkey, permit, reg, inc, emission...)."""
    protected: set[int] = set()
    owner = next((r for r in group if snap.owner_hotkey and r[3] == snap.owner_hotkey), None)
    if owner is not None:
        protected.add(owner[2])
    limit = max(snap.owner_immune_limit, 0)
    if limit and snap.owner_coldkey:
        mine = sorted((r for r in group if r[4] == snap.owner_coldkey and r[2] not in protected),
                      key=lambda r: -r[8])
        for r in mine[: max(0, limit - len(protected))]:
            protected.add(r[2])
    pool = [r for r in group if r[2] not in protected]
    free = [r for r in pool
            if max(0, snap.immunity_period - (snap.block - r[6])) == 0] or pool
    key_of = {r[2]: (r[8], r[6], r[2]) for r in free}
    if uid not in key_of:
        return None, len(free)
    mine_key = key_of[uid]
    return 1 + sum(1 for k in key_of.values() if k < mine_key), len(free)


def pack_weights(row: dict[int, float]) -> bytes:
    """Compact form of one validator's weights: zlib of (uid, weight as u16) pairs."""
    import struct
    import zlib

    pairs = sorted((int(m), min(65535, max(0, round(w * 65535)))) for m, w in row.items())
    return zlib.compress(b"".join(struct.pack("<HH", m, w) for m, w in pairs if w > 0))


def unpack_weights(blob: bytes) -> dict[int, float]:
    import struct
    import zlib

    raw = zlib.decompress(blob)
    return {m: w / 65535 for m, w in struct.iter_unpack("<HH", raw)}


def _to_sql(value):
    if isinstance(value, bool):
        return int(value)
    return value


def _neuron_from_row(data: dict) -> NeuronRecord:
    data = dict(data)
    data["active"] = bool(data["active"])
    data["validator_permit"] = bool(data["validator_permit"])
    return NeuronRecord.from_dict(data)
