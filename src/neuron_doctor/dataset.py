"""Small, shareable datasets cut from the recorded data (for demos and tests)."""

from __future__ import annotations

import gzip
import json
import shutil
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .store import Store

NOTES_KEY = "dataset_notes"


def export_dataset(
    src: Path,
    out: Path,
    netuids: list[int],
    start_block: int | None = None,
    end_block: int | None = None,
    notes: dict | None = None,
) -> int:
    """Copy snapshots of ``netuids`` between two blocks into a new database.

    A name ending in ``.gz`` is gzip-compressed. Returns the number of snapshots.
    """
    out = Path(out)
    gz = out.suffix == ".gz"
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "dataset.sqlite"
        count = 0
        with Store(src) as source, Store(target) as dest:
            for n in netuids:
                for snap in source.iter_snapshots(n, start_block, end_block):
                    count += dest.save(snap)
        _finish(target, notes)
        out.parent.mkdir(parents=True, exist_ok=True)
        if gz:
            with target.open("rb") as fi, gzip.open(out, "wb", compresslevel=9) as fo:
                shutil.copyfileobj(fi, fo)
        else:
            shutil.copyfile(target, out)
    return count


def _finish(path: Path, notes: dict | None) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute("DELETE FROM collector_runs")
        if notes:
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                (NOTES_KEY, json.dumps(notes, sort_keys=True)),
            )
        conn.commit()
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("VACUUM")
    finally:
        conn.close()


def set_notes(path: Path, notes: dict) -> None:
    """Attach notes (story, netuid, hotkey) to an uncompressed dataset."""
    _finish(Path(path), notes)


@contextmanager
def open_dataset(path: Path) -> Iterator[tuple[Store, dict]]:
    """Open a dataset (plain or .gz) read-only enough for a demo; yields (store, notes)."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "dataset.sqlite"
        if path.suffix == ".gz":
            with gzip.open(path, "rb") as fi, db.open("wb") as fo:
                shutil.copyfileobj(fi, fo)
        else:
            shutil.copyfile(path, db)
        notes = _read_notes(db)
        with Store(db) as store:
            yield store, notes


def _read_notes(db: Path) -> dict:
    conn = sqlite3.connect(db)
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (NOTES_KEY,)).fetchone()
    except sqlite3.OperationalError:
        row = None
    finally:
        conn.close()
    return json.loads(row[0]) if row else {}
