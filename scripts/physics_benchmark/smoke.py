"""Run one fixed pair per source, then compare both versions with published decisions."""

import json
from pathlib import Path

from checker_versions import BUNDLED, ORIGINAL
from summarize import counts, records

HERE = Path(__file__).resolve().parent
SAMPLE = {
    "00128": "Imaginarium",
    "07376": "SSR-3DFRONT",
    "08950": "handcrafted",
    "09130": "spatiallm",
}


def select(work):
    jobs = json.loads((work / "jobs.json").read_bytes())
    subset = [r for r in jobs if r[0] in SAMPLE]
    if len(subset) != len(SAMPLE) or {k: ds for k, ds, _ in subset} != SAMPLE:
        raise ValueError("Missing smoke-test scene")
    (work / "jobs.json").write_text(json.dumps(subset))


def verify(work, bundled=True):
    pending = set(SAMPLE)
    for ref in records(HERE / "results/reports.jsonl.gz"):
        key = ref["key"]
        if key not in pending:
            continue
        row = json.loads((work / "reports" / (key + ".json")).read_bytes())
        if row["checker"] != (BUNDLED if bundled else ORIGINAL):
            raise ValueError(f"Wrong checker for {key}")
        for field in ("blender", "key", "source", "scene"):
            if row[field] != ref[field]:
                raise ValueError(f"{key}: {field} mismatch")
        for v in ("v1", "v2"):
            counts(row[v])
            for field, expected in ref[v].items():
                if field != "seconds" and row[v][field] != expected:
                    raise ValueError(f"{key} {v}: {field} differs from the published report")
        print(f"Matched {row['source']} / {row['scene']} (V1 and V2)")
        pending.remove(key)
    if pending:
        raise ValueError(f"Missing published reports: {pending}")
