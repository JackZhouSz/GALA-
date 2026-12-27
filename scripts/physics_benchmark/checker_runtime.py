"""Blender imports for the public headless checker or an explicit original checkout."""

import os
import sys
from pathlib import Path

from checker_versions import CORE, validate

parent = Path(os.environ.get("CHECKER_PARENT", CORE)).resolve()
if parent == CORE:
    # Keep the module distinct from any user-installed Blender add-on.
    from core.placement_recorder import PLACEMENT_OT_export_merged as Operator
    from core.placement_recorder import physics_geometry
    from core.placement_recorder.physics_cache import SceneGeometryCache
    from core.placement_recorder.physics_config import checker_info
    from core.placement_recorder.physics_wall_attachment import infer_wall_mount_kind
else:
    sys.path.insert(0, str(parent))
    from placement_recorder import PLACEMENT_OT_export_merged as Operator
    from placement_recorder import physics_geometry
    from placement_recorder.physics_cache import SceneGeometryCache
    from placement_recorder.physics_config import checker_info
    from placement_recorder.physics_wall_attachment import infer_wall_mount_kind

FINGERPRINT = validate(checker_info(), parent)

__all__ = [
    "FINGERPRINT",
    "Operator",
    "SceneGeometryCache",
    "infer_wall_mount_kind",
    "physics_geometry",
]
