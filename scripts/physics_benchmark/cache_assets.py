"""Build normalized Blender geometry templates from the GALA asset directories."""

import argparse
import concurrent.futures
import json
import os
import subprocess
from pathlib import Path

from templates import find

SOURCE_MAP = {
    "SSR-3DFRONT": "3dfront",
    "Imaginarium": "imaginarium",
    "spatiallm": "imaginarium",
    "handcrafted": "auto",
}


def run(chunk):
    name, items = chunk
    path = Path("cache_jobs", f"{name:05}.json")
    path.write_text(json.dumps(items))
    command = [
        os.environ["BLENDER"],
        "-b",
        "--factory-startup",
        "--disable-autoexec",
        "-t",
        "1",
        "--python-exit-code",
        "1",
        "-P",
        str(Path(__file__).resolve().with_name("templates.py")),
        "--",
        str(path),
    ]
    with path.with_suffix(".log").open("w") as log:
        subprocess.run(command, check=True, stdout=log, stderr=log)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workers", type=int, default=2)
    args = p.parse_args()
    needed = set()
    for key, dataset, _ in json.loads(Path("jobs.json").read_text()):
        pair = json.loads(Path("inputs", key + ".json").read_text())
        for v in ("v1", "v2"):
            for item in pair[v]["objects"]:
                needed.add((SOURCE_MAP[dataset], item["jid"]))
    missing = sorted((ds, j) for ds, j in needed if find(ds, j) is None)
    print(len(needed), "source/asset pairs,", len(missing), "templates to create", flush=True)
    Path("cache_jobs").mkdir(exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        list(pool.map(run, [(i, missing[i : i + 24]) for i in range(0, len(missing), 24)]))
    if any(find(ds, k) is None for ds, k in needed):
        raise RuntimeError("Incomplete template cache")


if __name__ == "__main__":
    main()
