import unittest

from summarize import aggregate, counts


class TestMetrics(unittest.TestCase):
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
