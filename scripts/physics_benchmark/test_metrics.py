import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from checker_versions import BUNDLED, CORE, ORIGINAL
from summarize import aggregate, counts, records, summarize


class TestMetrics(unittest.TestCase):
    def test_bundled_fingerprint(self):
        root = CORE / "placement_recorder"
        files = [root / "__init__.py", *sorted(root.glob("physics_*.py"))]
        hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
        digest = hashlib.sha256(
            json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        self.assertEqual(digest, BUNDLED)
        self.assertNotEqual(BUNDLED, ORIGINAL)

    def test_reject_mixed_runs(self):
        src = records(Path(__file__).parent / "results/reports.jsonl.gz")
        first, second = next(src), next(src)
        src.close()
        self.assertEqual(first["checker"], ORIGINAL)
        second["checker"] = BUNDLED
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "1.json").write_text(json.dumps(first))
            (root / "2.json").write_text(json.dumps(second))
            with self.assertRaisesRegex(ValueError, "revision"):
                summarize(root, root / "results")

    def test_floor(self):
        r = dict(
            n=2,
            hard=[],
            invalid=[],
            mesh_count=2,
            duplicates=[],
            review=[{"kind": "reference_floor", "names": ["a"]}],
            status="needs_evidence",
        )
        c = counts(r)
        self.assertEqual(
            (c["candidate"], c["direct"], c["evidence_only"], c["four_flags"]), (0, 0, 1, 1)
        )

    def test_incomplete(self):
        with self.assertRaises(ValueError):
            counts(
                dict(
                    n=1, hard=[], invalid=[], mesh_count=0, duplicates=[], review=[], status="pass"
                )
            )

    def test_multiple_hits(self):
        r = dict(
            n=4,
            hard=[
                dict(kind="penetration", names=["a", "b"]),
                dict(kind="penetration", names=["a", "c"]),
            ],
            review=[],
            invalid=[],
            mesh_count=4,
            duplicates=[],
            status="needs_repair",
        )
        old = counts(r)
        clean = counts(dict(r, hard=[], status="pass"))
        review = counts(
            dict(
                r,
                hard=[],
                status="needs_evidence",
                review=[dict(kind="soft_contact", names=["b", "d"])],
            )
        )
        pairs = [[old, clean], [clean, review], [review, old], [old, review]]
        stats = aggregate(
            [
                {v + "_" + k: m for v, values in zip(("v1", "v2"), ab) for k, m in values.items()}
                for ab in pairs
            ]
        )
        self.assertEqual(stats["penetration"]["scenes_v1"], 2)
        self.assertEqual(stats["penetration"]["total_v1"], 4)
        self.assertEqual(stats["candidate"]["v1_only"], 2)
        self.assertEqual(stats["candidate"]["v2_only"], 1)
        self.assertEqual(stats["direct"]["both"], 0)
        self.assertEqual(stats["evidence_only"]["scenes_v2"], 2)


if __name__ == "__main__":
    unittest.main()
