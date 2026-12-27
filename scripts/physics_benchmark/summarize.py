"""Validate paired reports and recompute all published metrics without Blender."""

from __future__ import annotations

import argparse
import collections
import csv
import gzip
import json
from pathlib import Path

from checker_versions import BUNDLED, ORIGINAL

VERSIONS = ("v1", "v2")
EXPECTED = {"SSR-3DFRONT": 8620, "Imaginarium": 137, "spatiallm": 11734, "handcrafted": 300}
HARD = ("penetration", "missing_upward_support", "out_of_bounds")
ALERTS = (*HARD, "reference_floor")


def need(condition, message):
    if not condition:
        raise ValueError(message)


def counts(report):
    candidates = report["hard"]
    evidence = report["review"]
    counts = collections.Counter(x["kind"] for x in candidates)
    need(set(counts) <= set(HARD), ("unexpected candidate", counts))
    counts["reference_floor"] = sum(x["kind"] == "reference_floor" for x in evidence)
    for item in candidates + evidence:
        need(item["names"] and item["kind"] not in {"upstream_gate", "incomplete_report"}, item)
    status = (
        ("needs_repair_and_evidence" if evidence else "needs_repair")
        if candidates
        else ("needs_evidence" if evidence else "pass")
    )
    need(status == report["status"], status)
    need(
        report["n"] > 0 and not report["invalid"] and report["mesh_count"] == report["n"],
        report.get("invalid"),
    )
    return dict(
        objects=report["n"],
        direct=int(status == "pass"),
        candidate=int(bool(candidates)),
        evidence_only=int(status == "needs_evidence"),
        review_items=len(evidence),
        four_flags=int(any(counts[k] for k in ALERTS)),
        duplicates=len(report["duplicates"]),
        **{k: counts[k] for k in ALERTS},
    )


def records(path):
    if path.is_file():
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                yield json.loads(line)
    else:
        for file in sorted(path.glob("*.json")):
            yield json.loads(file.read_bytes())


def aggregate(rows):
    n = len(rows)
    result = {"scenes": n}
    for key in (
        "objects",
        "direct",
        "candidate",
        "evidence_only",
        "four_flags",
        *ALERTS,
        "duplicates",
        "review_items",
    ):
        a = [row["v1_" + key] for row in rows]
        b = [row["v2_" + key] for row in rows]
        v1 = sum(bool(x) for x in a)
        v2 = sum(bool(y) for y in b)
        removed = sum(x > 0 and y == 0 for x, y in zip(a, b))
        added = sum(x == 0 and y > 0 for x, y in zip(a, b))
        need(v2 - v1 == added - removed, key)
        result[key] = dict(
            total_v1=sum(a),
            total_v2=sum(b),
            scenes_v1=v1,
            scenes_v2=v2,
            pct_v1=round(100 * v1 / n, 5),
            pct_v2=round(100 * v2 / n, 5),
            delta_pp=round(100 * (v2 - v1) / n, 5),
            v1_only=removed,
            v2_only=added,
            both=v1 - removed,
            neither=n - v1 - added,
        )
    return result


def save_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def summarize(src, dest, work=None):
    dest.mkdir(parents=True, exist_ok=True)
    rows = []
    scenes = set()
    seen = set()
    stats = collections.Counter()
    issues = collections.Counter()
    reasons = collections.Counter()
    timings = []
    transitions = collections.Counter()
    fingerprint = None
    jobs = None
    if work:
        jobs = {k: (ds, sid) for k, ds, sid in json.loads((work / "jobs.json").read_bytes())}
    for record in records(src):
        k = record["key"]
        ds = record["source"]
        sid = record["scene"]
        if fingerprint is None:
            fingerprint = record["checker"]
            need(fingerprint in (ORIGINAL, BUNDLED), ("unknown checker", fingerprint))
        need(record["checker"] == fingerprint and record["blender"] == "5.0.1", ("revision", k))
        need(k not in seen and (ds, sid) not in scenes and ds in EXPECTED, ("scene", k, sid))
        seen.add(k)
        scenes.add((ds, sid))
        stats[ds] += 1
        if jobs is not None:
            layout = json.loads((work / "inputs" / (k + ".json")).read_bytes())
            need((ds, sid) == jobs[k] == (layout["source"], layout["scene"]), ("identity", k))
            for v in VERSIONS:
                need(
                    (record[v]["sha256"], record[v]["n"])
                    == (layout[v]["sha256"], len(layout[v]["objects"])),
                    ("input", k, v),
                )
        row = dict(dataset=ds, scene_id=sid)
        for v in VERSIONS:
            r = record[v]
            row[v + "_status"] = r["status"]
            row.update({v + "_" + j: val for j, val in counts(r).items()})
            for task in r["review"]:
                reasons[(v, task.get("reason", task["kind"]))] += 1
            for task in r["hard"]:
                if task["kind"] == "penetration":
                    label = (
                        "wall"
                        if "Wall_Back" in task["names"]
                        else "floor"
                        if "Floor" in task["names"]
                        else "object"
                    )
                    issues[(v, label)] += 1
        transitions[(row["v1_status"], row["v2_status"])] += 1
        timings.append((record["start"], record["end"], record["index"]))
        rows.append(row)
    need(dict(stats) == EXPECTED and len(rows) == 20791, ("incomplete batch", len(rows), stats))
    rows.sort(key=lambda row: (row["dataset"], row["scene_id"]))
    summary = aggregate(rows)
    need([summary["objects"]["total_" + v] for v in VERSIONS] == [284909, 284900], "inventory")
    need(
        all(
            sum(summary[key]["scenes_" + v] for key in ("candidate", "evidence_only", "direct"))
            == len(rows)
            for v in VERSIONS
        ),
        "partition",
    )
    full = dict(
        checker=fingerprint,
        blender="5.0.1",
        profile="centimeter",
        acceptance="basic",
        all=summary,
        by_source={ds: aggregate([r for r in rows if r["dataset"] == ds]) for ds in EXPECTED},
        reasons={v: {s: n for (t, s), n in sorted(reasons.items()) if t == v} for v in VERSIONS},
        penetration_pairs={
            v: {s: n for (t, s), n in sorted(issues.items()) if t == v} for v in VERSIONS
        },
        transitions=[dict(v1=x, v2=y, n=n) for (x, y), n in sorted(transitions.items())],
        timing=dict(
            elapsed_s=round(max(t[1] for t in timings) - min(t[0] for t in timings), 2),
            indexed_pairs=sum(t[2] for t in timings),
        ),
    )
    (dest / "summary.json").write_text(json.dumps(full, indent=2, ensure_ascii=False) + "\n")
    save_csv(dest / "scenes.csv", rows)
    print(
        json.dumps(
            {
                "scenes": len(rows),
                "direct": summary["direct"],
                "candidate": summary["candidate"],
                "four_flags": summary["four_flags"],
            }
        )
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path, help="reports directory or public reports.jsonl.gz")
    p.add_argument("dest", type=Path)
    p.add_argument("--work", type=Path, help="check against inputs/ and jobs.json from prepare.py")
    a = p.parse_args()
    summarize(a.source, a.dest, a.work)
