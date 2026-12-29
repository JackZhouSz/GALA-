"""Recompute combined V2.1 acceptance from mesh reports and recorded reviews."""

import argparse
import collections
import json
from pathlib import Path

from summarize import counts, EXPECTED, need, records, save_csv

RESULTS = Path(__file__).resolve().parent / "results"


def combined(reports, reviews, output):
    pending = {}
    for record in records(reviews):
        key = record["key"]
        need(key not in pending and record["methods"], ("bad review record", key))
        pending[key] = record
    rows = []
    sources = collections.Counter()
    provenance = collections.Counter()
    decisions = collections.Counter()
    seen = set()
    for report in records(reports):
        key = report["key"]
        scene = (report["source"], report["scene"])
        need(key not in seen and scene not in seen, ("duplicate scene", key))
        seen.update([key, scene])
        sources[scene[0]] += 1
        layout = report["v2"]
        stats = counts(layout)
        tasks = layout["hard"] + layout["review"]
        status = "geometry_pass"
        if tasks:
            review = pending.pop(key, None)
            need(review and review["sha256"] == layout["sha256"], ("missing or stale review", key))
            items = review["methods"]
            need([item["task"] for item in items] == tasks, ("changed review tasks", key))
            for item in items:
                need(item["basis"] and item["origin"] in {"retained", "rechecked"}, key)
                need(item["decision"] in {"accept", "reject"}, key)
                provenance[item["origin"]] += 1
            status = "review_pass" if all(item["decision"] == "accept" for item in items) else "failed"
        decisions[status] += 1
        rows.append(dict(
            source=scene[0], scene_id=scene[1], geometry=layout["status"],
            detected_issue=stats["four_flags"], review_items=len(tasks), combined=status,
        ))
    need(not pending and dict(sources) == EXPECTED, "Incomplete inventory or unused reviews")
    summary = dict(
        scenes=len(rows),
        geometry_pass=decisions["geometry_pass"],
        review_pass=decisions["review_pass"],
        failed=decisions["failed"],
        accepted=decisions["geometry_pass"] + decisions["review_pass"],
        review_items=dict(sorted(provenance.items())),
    )
    output.mkdir(parents=True, exist_ok=True)
    save_csv(output / "combined.csv", sorted(rows, key=lambda row: (row["source"], row["scene_id"])))
    (output / "joint_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports", type=Path, default=RESULTS / "reports.jsonl.gz")
    parser.add_argument("--reviews", type=Path, default=RESULTS / "review.jsonl.gz")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(combined(args.reports, args.reviews, args.out))
