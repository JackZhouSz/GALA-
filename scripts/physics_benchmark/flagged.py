"""Export a review list for every V2 scene with a monitored signal."""

import argparse
import csv
import re
from pathlib import Path

from summarize import records

RUG_NAME = re.compile(r"(?:rug|carpet|capet|doormat|floor_mat)", re.IGNORECASE)


def extract(src, dest):
    rows = []
    for r in records(src):

        def alerts(version):
            return version["hard"] + [
                t for t in version["review"] if t["kind"] == "reference_floor"
            ]

        before = alerts(r["v1"])
        for issue in alerts(r["v2"]):
            names = issue["names"]
            rows.append(
                dict(
                    dataset=r["source"],
                    scene_id=r["scene"],
                    v1_status=r["v1"]["status"],
                    new_flagged_scene=int(not before),
                    signal=issue["kind"],
                    instance_a=names[0],
                    instance_b=names[1] if len(names) > 1 else "",
                    depth_m=issue.get("depth_m", ""),
                    rug_name_hint=int(any(RUG_NAME.search(n) for n in names)),
                )
            )
    rows.sort(
        key=lambda x: (
            -x["new_flagged_scene"],
            x["dataset"],
            x["scene_id"],
            x["signal"],
            x["instance_a"],
        )
    )
    with dest.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            lineterminator="\n",
            fieldnames=[
                "dataset",
                "scene_id",
                "v1_status",
                "new_flagged_scene",
                "signal",
                "instance_a",
                "instance_b",
                "depth_m",
                "rug_name_hint",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)
    print(
        "V2 signals",
        len(rows),
        "penetrations with a rug-like name",
        sum(x["rug_name_hint"] for x in rows if x["signal"] == "penetration"),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    extract(args.archive, args.output)
