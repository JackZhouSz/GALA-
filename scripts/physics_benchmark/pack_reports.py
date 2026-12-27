"""Create deterministic gzip/JSON Lines containing the paired checker decisions."""

import argparse
import gzip
import json
from pathlib import Path

from summarize import summarize


def pack(work, dest):
    files = sorted((work / "reports").glob("*.json"))
    if len(files) != 20791:
        raise ValueError(f"Expected 20791 complete pairs, found {len(files)}")
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / "reports.jsonl.gz"
    tmp = dest / "reports.partial.gz"
    with tmp.open("wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as out:
        for f in files:
            rec = json.loads(f.read_bytes())
            if f.stem != rec["key"]:
                raise ValueError(f)
            out.write(
                (
                    json.dumps(
                        rec,
                        sort_keys=True,
                        ensure_ascii=False,
                        allow_nan=False,
                        separators=(",", ":"),
                    )
                    + "\n"
                ).encode()
            )
    summarize(tmp, dest, work)
    tmp.replace(path)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("work", type=Path)
    p.add_argument("dest", type=Path)
    a = p.parse_args()
    pack(a.work, a.dest)
