"""Bounded, resumable CPU dispatcher. Start with a fresh output directory."""

import concurrent.futures as cf
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path
from threading import Lock

from templates import find

log_lock = Lock()


def run(task):
    batch, index = task
    batch = [x for x in batch if not Path("reports", x + ".json").exists()]
    if not batch:
        return []
    t = time.time()
    env = dict(
        os.environ,
        CUDA_VISIBLE_DEVICES="",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    env.pop("COMPONENT_INDEX", None)
    if index:
        env["COMPONENT_INDEX"] = "1"
    command = [
        env["BLENDER"],
        "-b",
        "--factory-startup",
        "--disable-autoexec",
        "-t",
        "1",
        "--python-exit-code",
        "1",
        "-P",
        str(Path(__file__).with_name("worker.py").resolve()),
        "--",
        *batch,
    ]
    if env.get("WRAPPER"):
        command.insert(0, env["WRAPPER"])
    try:
        with Path("logs", batch[0] + ".log").open("a") as log:
            rc = subprocess.run(command, stdout=log, stderr=log, env=env, timeout=2700).returncode
    except subprocess.TimeoutExpired:
        rc = "timeout"
    bad = [k for k in batch if not Path("reports", k + ".json").exists()]
    event = dict(keys=batch, index=index, bad=bad, seconds=time.time() - t, end=time.time(), rc=rc)
    with log_lock:
        print(json.dumps(event), flush=True)
    return bad


def dispatch():
    for d in ("logs", "reports"):
        Path(d).mkdir(exist_ok=True)
    sizes = {}
    items = []
    for k, d, s in json.load(open("jobs.json")):
        p = json.load(open("inputs/" + k + ".json"))
        assets = set()
        for row in [p["v1"], p["v2"]]:
            for o in row["objects"]:
                key = (d, o["jid"])
                if key not in sizes:
                    f = find(*key)
                    if f is None:
                        raise FileNotFoundError(key)
                    sizes[key] = f.stat().st_size
                assets.add(key)
        items.append((k, sum(sizes[u] for u in assets), max(sizes[u] for u in assets)))
    items.sort(key=lambda q: -q[1])
    big = [k for k, n, m in items if m > 180000000]
    rest = [k for k, n, m in items if m <= 180000000]
    # Interleave smaller jobs to reduce peak memory.
    normal = [[k] for k in rest[:800]]
    normal.extend(rest[j : j + 4] for j in range(800, len(rest), 4))
    random.Random(42).shuffle(normal)
    print(
        json.dumps(
            dict(start=time.time(), dense=len(big), regular=len(rest), templates=len(sizes))
        ),
        flush=True,
    )
    index = Path(__file__).with_name("bounds.so").exists()
    with (
        cf.ThreadPoolExecutor(int(sys.argv[1])) as main,
        cf.ThreadPoolExecutor(int(sys.argv[2])) as dense,
    ):
        x = dense.map(run, [([k], index) for k in big])
        y = main.map(run, [(batch, False) for batch in normal])
        bad = [k for r in y for k in r] + [k for r in x for k in r]
    print(json.dumps(dict(time=time.time(), retry=bad)), flush=True)
    with cf.ThreadPoolExecutor(min(4, int(sys.argv[2]))) as e:
        missing = [k for r in e.map(run, [([k], index) for k in bad]) for k in r]
    print(json.dumps(dict(finish=time.time(), missing=missing)), flush=True)
    if missing:
        raise RuntimeError(missing)


if __name__ == "__main__":
    dispatch()
