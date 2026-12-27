"""Prepare, run and aggregate the paired 3DISH mesh benchmark."""

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import smoke
from checker_versions import CORE

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ["v1", "v2", "assets", "work"]:
        parser.add_argument("--" + key.replace("_", "-"), type=Path, required=True)
    parser.add_argument(
        "--checker-parent",
        type=Path,
        default=CORE,
        help="Optional parent of the original pinned add-on. Defaults to the bundled core.",
    )
    parser.add_argument("--blender", default="blender")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--dense-workers", type=int, default=1)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prepare-only", action="store_true")
    mode.add_argument(
        "--smoke", action="store_true", help="Verify four paired scenes against the archive."
    )
    args = parser.parse_args()
    blender = shutil.which(args.blender)
    if not blender:
        parser.error("Blender 5.0.1 was not found")
    if args.work.resolve() == HERE or min(args.workers, args.dense_workers) < 1:
        parser.error("Invalid output or worker count")
    work = args.work.resolve()
    if args.smoke:
        work = work / "smoke"
        if (work / "reports").exists():
            parser.error("Use a fresh --work directory for the smoke test")
    work.mkdir(parents=True, exist_ok=True)
    env = dict(
        os.environ,
        BLENDER=str(Path(blender).resolve()),
        GALA_SCRIPTS=str(HERE.parent),
        DATASETS_ROOT=str(args.assets.resolve()),
        CHECKER_PARENT=str(args.checker_parent.resolve()),
        TEMPLATE_DIR=str(work / "templates"),
        PYTHONDONTWRITEBYTECODE="1",
        OMP_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        CUDA_VISIBLE_DEVICES="",
    )

    def call(script, *argv, log=None):
        subprocess.run(
            [sys.executable, "-B", str(HERE / script), *map(str, argv)],
            env=env,
            cwd=work,
            check=True,
            stdout=log,
            stderr=subprocess.STDOUT,
        )

    if not (args.checker_parent / "placement_recorder/physics_check.py").is_file():
        parser.error("Expected placement_recorder under --checker-parent")
    if not (HERE.parent / "visualize_layout.py").is_file():
        parser.error("Run from scripts/physics_benchmark in the GALA checkout")
    version = subprocess.check_output([blender, "--version"], env=env, text=True)
    if not version.startswith("Blender 5.0.1\n"):
        parser.error("Use Blender 5.0.1 to match the published run")
    start = time.monotonic()
    call("prepare.py", "--v1", args.v1.resolve(), "--v2", args.v2.resolve(), "--out", work)
    if args.prepare_only:
        return
    if args.smoke:
        smoke.select(work)
    call("cache_assets.py", "--workers", args.workers)
    with (work / "progress.jsonl").open("a") as log:
        call("dispatch.py", args.workers, args.dense_workers, log=log)
    if args.smoke:
        smoke.verify(work, args.checker_parent.resolve() == CORE)
    else:
        call("pack_reports.py", work, work / "results")
    print("Completed in", round(time.monotonic() - start, 1), "seconds")


if __name__ == "__main__":
    main()
