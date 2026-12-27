"""Run in headless Blender. Prepare geometry-only templates once per asset."""

import hashlib
import json
import os
import sys
from pathlib import Path


def cache_id(source, jid):
    ds = {
        "SSR-3DFRONT": "3dfront",
        "Imaginarium": "imaginarium",
        "spatiallm": "imaginarium",
        "handcrafted": "auto",
    }.get(source, source)
    return hashlib.sha256((ds + "@" + jid).encode()).hexdigest() + ".blend"


def find(source, jid):
    for root in os.environ["TEMPLATE_DIR"].split(os.pathsep):
        p = Path(root) / cache_id(source, jid)
        if p.is_file():
            return p
    return None


if __name__ == "__main__":
    import bpy

    sys.path.insert(0, os.environ["GALA_SCRIPTS"])
    import visualize_layout as vl

    data = Path(os.environ["DATASETS_ROOT"])
    vl.IMAGINARIUM_ASSETS_DIR = data / "Imaginarium/imaginarium_assets"
    vl.THREED_FUTURE_MODEL_DIR = data / "3D-FRONT/3D-FUTURE-model"
    dest = Path(os.environ["TEMPLATE_DIR"].split(os.pathsep)[0])
    dest.mkdir(exist_ok=True, parents=True)
    items = json.load(open(sys.argv[-1]))
    for ds, jid in items:
        if find(ds, jid):
            continue
        if Path(jid).name != jid or jid in (".", ".."):
            raise ValueError(jid)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.context.scene.tool_settings.transform_pivot_point = "BOUNDING_BOX_CENTER"
        obj = vl.import_asset(jid, "Template", [0, 0, 0], [1, 1, 1], [0, 0, 0], dataset=ds)
        if not obj:
            raise ValueError((ds, jid))
        if obj.modifiers or obj.data.shape_keys:
            bpy.context.view_layer.update()
            evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            baked = bpy.data.meshes.new_from_object(evaluated)
            obj.modifiers.clear()
            obj.data = baked
        obj.data.materials.clear()
        p = dest / cache_id(ds, jid)
        tmp = p.with_suffix(".part.blend")
        bpy.data.libraries.write(str(tmp), {obj.data}, compress=False)
        tmp.replace(p)
