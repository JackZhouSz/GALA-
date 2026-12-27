"""Check matching asset transforms and count zero-sized entries in each revision."""

import collections
import json
from pathlib import Path


def inventory(root):
    data = collections.Counter()
    for key, ds, scene in json.loads((root / "jobs.json").read_bytes()):
        pair = json.loads((root / "inputs" / (key + ".json")).read_bytes())
        for ver in ["v1", "v2"]:
            r = pair[ver]
            data[ver + "_zero_axes_objects"] += sum(min(o["size"]) <= 0 for o in r["objects"])
            data[ver + "_zero_axes_scenes"] += int(any(min(o["size"]) <= 0 for o in r["objects"]))
        a, b = pair["v1"], pair["v2"]
        data["height_changed"] += int(a["height"] != b["height"])
        data["boundary_changed"] += int(a["boundary"] != b["boundary"])

        def signature(row):
            return [
                (
                    o["jid"],
                    o["center"],
                    o["size"],
                    o.get("rotation", [0, 0, 0]),
                    o.get("short_desc"),
                    o.get("category"),
                    o.get("desc"),
                )
                for o in row["objects"]
            ]

        if (
            a["height"] == b["height"]
            and a["boundary"] == b["boundary"]
            and signature(a) == signature(b)
        ):
            data["identical_checker_inputs"] += 1
            p = root / "reports" / (key + ".json")
            if p.exists():
                q = json.loads(p.read_bytes())
                for k in ("status", "hard", "review", "n", "mesh_count"):
                    if q["v1"][k] != q["v2"][k]:
                        raise ValueError((key, k))
                data["identical_paired_results"] += 1
    return dict(data)


if __name__ == "__main__":
    import sys

    print(json.dumps(inventory(Path(sys.argv[1])), indent=2))
