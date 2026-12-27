"""Run the unmodified GALA placement checker gate twice for each paired scene."""

import json
import math
import os
import sys
import time
import traceback
from pathlib import Path

import bpy

sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ["CHECKER_PARENT"]]
from placement_recorder import PLACEMENT_OT_export_merged as Operator
from placement_recorder.physics_cache import SceneGeometryCache
from placement_recorder.physics_config import checker_info
from placement_recorder.physics_wall_attachment import infer_wall_mount_kind
from templates import find

EXPECTED = "6cd16f83eac9de9e26395ce8da27eeb3c4ed5b66baed90f132f2a1096b4d516e"
if checker_info()["source_sha256"] != EXPECTED:
    raise RuntimeError("Unexpected checker revision")
if os.environ.get("COMPONENT_INDEX"):
    import component_index

    component_index.install()


def structure(name, vertices, faces):
    data = bpy.data.meshes.new(name + "Mesh")
    data.from_pydata(vertices, [], faces)
    data.update()
    ob = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def room(points, height):
    p = [(float(x), float(y)) for x, y in points]
    if p[0] == p[-1]:
        p.pop()
    area = sum(x * v - y * u for (x, y), (u, v) in zip(p, p[1:] + p[:1]))
    if abs(area) < 1e-8 or height <= 0:
        raise ValueError("Invalid room")
    if area < 0:
        p.reverse()
    floor = structure("Floor", [(x, y, 0.0) for x, y in p], [list(range(len(p)))])
    floor["boundary_polygon"] = [n for xy in p for n in xy]
    vertices = []
    faces = []
    for (x, y), (u, v) in zip(p, p[1:] + p[:1]):
        length = math.hypot(u - x, v - y)
        if length < 1e-8:
            continue
        dx, dy = 0.1 * (v - y) / length, 0.1 * (x - u) / length
        quad = [(x, y), (x + dx, y + dy), (u + dx, v + dy), (u, v)]
        i = len(vertices)
        vertices.extend((a, b, z) for z in (0.0, height) for a, b in quad)
        for f in (
            (0, 3, 2, 1),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ):
            faces.append([i + k for k in f])
    structure("Wall_Back", vertices, faces)


def run(key):
    start = time.time()
    pair = json.loads(Path("inputs", key + ".json").read_bytes())
    bpy.ops.wm.read_factory_settings(use_empty=True)
    cache = SceneGeometryCache()
    templates = {}
    out = {
        "key": key,
        "source": pair["source"],
        "scene": pair["scene"],
        "start": start,
        "checker": EXPECTED,
        "blender": bpy.app.version_string,
        "index": bool(os.environ.get("COMPONENT_INDEX")),
    }
    for version in ("v1", "v2"):
        t = time.time()
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        row = pair[version]
        room(row["boundary"], row["height"])
        assets = []
        for j, item in enumerate(row["objects"]):
            jid = item["jid"]
            if jid not in templates:
                path = find(pair["source"], jid)
                if path is None:
                    raise FileNotFoundError(jid)
                with bpy.data.libraries.load(str(path), link=False) as (src, dst):
                    assert len(src.meshes) == 1
                    dst.meshes = list(src.meshes)
                templates[jid] = dst.meshes[0]
            obj = bpy.data.objects.new(jid, templates[jid])
            bpy.context.scene.collection.objects.link(obj)
            obj.location = item["center"]
            obj.dimensions = item["size"]
            obj.rotation_euler = tuple(math.radians(x) for x in item.get("rotation", [0, 0, 0]))
            obj["object_id"] = j
            for k in ("jid", "short_desc", "category", "desc"):
                if isinstance(item.get(k), str):
                    obj[k] = item[k]
            kind = infer_wall_mount_kind(item)
            if kind:
                obj["physics_mount_kind"] = kind
            assets.append(obj)
        bpy.context.view_layer.update()
        rep = Operator.check_physics_report(
            bpy.context, assets, geometry_cache=cache, profile="centimeter", acceptance="basic"
        )
        assert len(rep["checked_assets"]) == len(row["objects"])
        assert set(rep["checked_structures"]) == {"Wall_Back", "Floor"}
        assert set(rep["completed_checks"]) >= {"mesh", "collision", "support", "boundary"}
        assert rep["checker_info"]["source_sha256"] == EXPECTED
        decision = rep["decision"]
        out[version] = dict(
            sha256=row["sha256"],
            n=len(assets),
            seconds=time.time() - t,
            status=decision["status"],
            hard=decision["repair_candidates"],
            review=decision["evidence_tasks"],
            duplicates=rep["basic_physics"]["duplicates"],
            invalid=[e for e in rep["unresolved"] if e["reason"] == "invalid_mesh"],
            mesh_count=len(rep["mesh_evidence"]) - 2,
        )
        print(key, version, out[version]["status"], round(time.time() - t, 2), flush=True)
    out["end"] = time.time()
    dst = Path("reports", key + ".json")
    tmp = dst.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    tmp.replace(dst)


if __name__ == "__main__":
    for key in sys.argv[sys.argv.index("--") + 1 :]:
        try:
            run(key)
        except Exception:
            traceback.print_exc()
