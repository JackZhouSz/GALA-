"""Blender smoke tests using generated geometry only. Run in a fresh background process."""

import sys
import unittest
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from worker import Operator, SceneGeometryCache, room, structure


def blocks(name, *boxes):
    vertices = []
    faces = []
    for (x, y, z), (u, v, w) in boxes:
        start = len(vertices)
        vertices.extend((a, b, h) for h in (z, w) for a, b in ((x, y), (u, y), (u, v), (x, v)))
        for quad in (
            (0, 3, 2, 1),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ):
            faces.append([start + j for j in quad])
    return structure(name, vertices, faces)


class CoreTests(unittest.TestCase):
    def setUp(self):
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        room([(-3, -3), (3, -3), (3, 3), (-3, 3)], 3)
        self.cache = SceneGeometryCache()

    def check(self, *objects):
        bpy.context.view_layer.update()
        report = Operator.check_physics_report(
            bpy.context,
            objects,
            geometry_cache=self.cache,
            profile="centimeter",
            acceptance="basic",
        )
        self.assertEqual(set(report["checked_assets"]), {o.name for o in objects})
        self.assertEqual(len(report["mesh_evidence"]), len(objects) + 2)
        return report

    def test_height_and_cache(self):
        cube = blocks("Cube", ((0, 0, 0), (1, 1, 1)))
        self.assertTrue(self.check(cube)["decision"]["accepted"])
        cube.location.z = 0.2
        self.assertIn("Cube", self.check(cube)["floating"])
        cube.location.z = -0.04
        self.assertTrue(self.check(cube)["below_floor"])
        cube.location.z = 0
        self.assertTrue(self.check(cube)["decision"]["accepted"])

    def test_boundary(self):
        obj = blocks("Box", ((2.8, 0, 0), (3.3, 1, 1)))
        self.assertTrue(self.check(obj)["out_of_bounds"])

    def test_solid_burial(self):
        shell = blocks("Solid", ((0, 0, 0), (1, 1, 1)))
        item = blocks("Item", ((0.2, 0.2, 0.2), (0.4, 0.4, 0.4)))
        self.assertTrue(self.check(shell, item)["penetration_pairs"])

    def test_cabinet_cavity(self):
        cabinet = blocks(
            "Cabinet",
            ((0, 0, 0), (1, 1, 0.1)),
            ((0, 0, 0.1), (0.1, 1, 1)),
            ((0.9, 0, 0.1), (1, 1, 1)),
            ((0.1, 0.9, 0.1), (0.9, 1, 1)),
        )
        item = blocks("Item", ((0.3, 0.3, 0.1), (0.5, 0.5, 0.35)))
        report = self.check(cabinet, item)
        self.assertFalse(report["penetration_pairs"])
        self.assertTrue(report["support_evidence"]["Item"]["rooted"])

    def test_floating_stack(self):
        base = blocks("Base", ((0, 0, 1), (1, 1, 1.1)))
        top = blocks("Top", ((0, 0, 1.1), (1, 1, 1.2)))
        report = self.check(base, top)
        self.assertFalse(report["decision"]["accepted"])
        for name in ("Base", "Top"):
            self.assertFalse(report["support_evidence"][name]["rooted"])


if __name__ == "__main__":
    if not bpy.app.background:
        raise RuntimeError("Start Blender with -b --factory-startup")
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CoreTests)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Geometry smoke tests failed")
