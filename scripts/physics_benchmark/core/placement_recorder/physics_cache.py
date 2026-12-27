"""Explicit per-scene cache of exact world-space MeshGeometry inputs.

Create one SceneGeometryCache per scene and call retain_names with the current
object names on each scene check. Storage is bounded by those names, with one
current geometry and input snapshot per name; no historical or global cache.
"""
import hashlib
import math
import operator
import struct

from .physics_geometry import MeshGeometry


def _snapshot(verts, tris):
    """Freeze inputs before Blender's Vector conversion can lose precision."""
    vertices = []
    triangles = []
    for vertex in verts:
        coordinates = tuple(float(c) for c in vertex)
        if len(coordinates) != 3 or not all(math.isfinite(c) for c in coordinates):
            raise ValueError('World vertices must have three finite coordinates')
        vertices.append(coordinates)
    for triangle in tris:
        try:
            indices = tuple(operator.index(i) for i in triangle)
        except TypeError as exc:
            raise ValueError('Triangle indices must be integers') from exc
        if len(indices) != 3 or any(i < 0 or i >= len(vertices) for i in indices):
            raise ValueError('Triangles must have three valid vertex indices')
        triangles.append(indices)
    # Counts separate the vertex/triangle sections. Preserve all vertices,
    # including loose ones, and triangle order/winding/degenerate triangles.
    data = bytearray(struct.pack('!QQ', len(vertices), len(triangles)))
    for vertex in vertices:
        data.extend(struct.pack('!ddd', *vertex))
    for triangle in triangles:
        data.extend(struct.pack('!QQQ', *triangle))
    exact = bytes(data)
    return vertices, triangles, hashlib.sha256(exact).digest(), exact


class SceneGeometryCache:
    """Reuse geometry only for byte-identical finite coordinates and indices.

    Inputs are world-space coordinates represented as Python floats (binary64)
    and integer triangle indices. No rounding or Blender float32 conversion is
    used for the key. Returned geometry is shared; callers must treat its mesh
    vertices/triangles as read-only. Use a consistent factory within a cache.
    """

    def __init__(self):
        self._entries = {}

    def get(self, name, verts, tris, factory=None):
        """Return current MeshGeometry or build via factory(name, verts, tris).

        Default factory resolves this module's MeshGeometry at call time.
        Invalid inputs or a failed factory evict this name and propagate the
        exception, so a failed rebuild cannot leave a stale cached geometry.
        """
        try:
            vertices, triangles, digest, exact = _snapshot(verts, tris)
            previous = self._entries.get(name)
            if previous is not None and previous[0] == digest and previous[1] == exact:
                return previous[2]
            geometry = (MeshGeometry if factory is None else factory)(
                name, vertices, triangles)
        except Exception:
            self._entries.pop(name, None)
            raise
        self._entries[name] = (digest, exact, geometry)
        return geometry

    def retain_names(self, names):
        """Release entries whose names are absent from the current scene."""
        retained = set(names)
        for name in tuple(self._entries):
            if name not in retained:
                del self._entries[name]
