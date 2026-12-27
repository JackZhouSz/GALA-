"""Prepare the complete, unaugmented V1/V2 comparison from pinned public releases."""

import argparse
import hashlib
import json
import re
import tarfile
from pathlib import Path

SOURCES = ("SSR-3DFRONT", "Imaginarium", "spatiallm", "handcrafted")
VERSIONS = ("v1", "v2")
HERE = Path(__file__).resolve().parent


def load(root, version):
    expected = json.loads((HERE / "revisions.json").read_text())[version]["files"]
    data = {}
    for source in SOURCES:
        name = "scenes/" + source + "_scenes.tar.gz"
        path = root / name
        assert hashlib.sha256(path.read_bytes()).hexdigest() == expected[name], path
        with tarfile.open(path, "r|gz") as archive:
            for f in archive:
                if (
                    not f.isfile()
                    or not f.name.startswith(source + "/filtered_scenes/")
                    or not f.name.endswith(".json")
                ):
                    continue
                if re.search(r"_rot(90|180|270)\.json$", f.name):
                    continue
                raw = archive.extractfile(f).read()
                scene = json.loads(raw)
                key = (source, scene["scene_id"])
                assert key not in data and scene["objects"]
                keep = ("jid", "center", "size", "rotation", "short_desc", "desc", "category")
                data[key] = dict(
                    sha256=hashlib.sha256(raw).hexdigest(),
                    boundary=scene["boundary"],
                    height=scene.get("scene_height") or 2.8,
                    objects=[{k: o[k] for k in keep if k in o} for o in scene["objects"]],
                )
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for k in (*VERSIONS, "out"):
        parser.add_argument("--" + k, type=Path, required=True)
    args = parser.parse_args()
    versions = [load(getattr(args, v), v) for v in VERSIONS]
    assert versions[0].keys() == versions[1].keys() and len(versions[0]) == 20791
    path = args.out / "inputs"
    path.mkdir(parents=True, exist_ok=True)
    jobs = []
    counts = [0, 0]
    for i, key in enumerate(sorted(versions[0])):
        ds, sid = key
        record = dict(source=ds, scene=sid)
        for j, v in enumerate(VERSIONS):
            record[v] = versions[j][key]
            counts[j] += len(record[v]["objects"])
        stem = f"{i:05}"
        out = path / (stem + ".json")
        out.write_text(
            json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        )
        jobs.append([stem, ds, sid])
    assert counts == [284909, 284900], counts
    (args.out / "jobs.json").write_text(json.dumps(jobs, ensure_ascii=False))
    print("Paired scenes:", len(jobs), "objects:", counts)


if __name__ == "__main__":
    main()
