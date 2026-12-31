"""The frozen eviction forward test scored twice: with every eviction, and without
the evictions whose last-seen and gone-by snapshots straddle the 30 Dec data gap
(their exact eviction block is unknown within ~2,300 blocks).
Run: python -I prospective_gap.py <prospective dir> <db> <out.json>
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

from neuron_doctor.prospective import eviction_blocks_from, score
from neuron_doctor.store import Store


def main(folder, db, out):
    src = Path(folder)
    with Store(db, read_only=True) as store:
        blocks = sorted(set(store.blocks(13)))
        gaps = [(a, b) for a, b in zip(blocks, blocks[1:], strict=False) if b - a > 500]
        full = score(str(src), eviction_blocks_from(store))
        tmp = Path(tempfile.mkdtemp())
        shutil.copy(src / "manifest.json", tmp / "manifest.json")
        dropped = 0
        with open(src / "log.jsonl") as f, open(tmp / "log.jsonl", "w") as g:
            for line in f:
                r = json.loads(line)
                if r.get("type") == "eviction" and any(
                        r["last_seen_block"] <= a and r["gone_by_block"] >= b for a, b in gaps):
                    dropped += 1
                    continue
                g.write(line)
        without = score(str(tmp), eviction_blocks_from(store))
    res = {"gaps": gaps, "gap_evictions_removed": dropped, "all": full, "without_gap": without}
    Path(out).write_text(json.dumps(res, indent=1))
    for k in ("all", "without_gap"):
        print(k, res[k]["totals"], res[k].get("log_intact"))


if __name__ == "__main__":
    main(*sys.argv[1:4])
