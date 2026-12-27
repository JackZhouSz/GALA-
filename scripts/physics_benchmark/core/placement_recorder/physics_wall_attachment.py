"""Opt-in flush wall mounts, with bounded actual back-patch contact evidence.

No bpy dependency at import time: the record inference helper is pure. Geometry
uses the checker's world-space MeshGeometry and never certifies collision clear.
"""
from collections.abc import Mapping
import re

MOUNT_KINDS = frozenset({'wall_art', 'wall_mounted'})
GEOMETRY_GUARD = 1e-6
FACE_LIMIT = 4096
VERTEX_LIMIT = 16384
WALL_LIMIT = 16
PARALLEL_SINE = .01
CANDIDATE_LIMIT = 64
COVERAGE_WORK_LIMIT = 65536
COVERAGE_FRAGMENT_LIMIT = 256


def infer_wall_mount_kind(record):
    """Return 'wall_art' / 'wall_mounted' or None from a source record.

    Curated physics_mount_kind wins. Alternatively mount_intent='wall_mounted'
    declares curated purpose. Text uses only semantic fields, not IDs/paths or
    parent names; a book token vetoes text inference across all fields.
    """
    if not isinstance(record, Mapping):
        return None
    explicit = record.get('physics_mount_kind')
    if explicit is not None:
        return explicit if isinstance(explicit, str) and explicit in MOUNT_KINDS else None
    if record.get('mount_intent') == 'wall_mounted':
        return 'wall_mounted'
    texts = []
    for field in ('name', 'asset_name', 'category', 'type', 'label', 'purpose',
                  'description', 'short_description', 'desc', 'short_desc'):
        value = record.get(field)
        if isinstance(value, str):
            value = re.sub(r'([a-z])([A-Z])', r'\1 \2', value)
            texts.append(re.sub(r'[^a-z0-9]+', ' ', value.lower()).strip())
    if any(re.search(r'\bbooks?\b', text) for text in texts):
        return None
    art = r'\b(?:wall ?paintings?|(?:framed ?)?wall ?arts?|murals?|posters?)\b'
    fixtures = r'\bwall ?(?:lamps?|mirrors?)\b'
    for text in texts:
        if re.search(art, text):
            return 'wall_art'
        if re.search(fixtures, text):
            return 'wall_mounted'
    return None


def _cross(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _clip_halfplane(poly, a, b, inside):
    result = []
    for p, q in zip(poly, poly[1:] + poly[:1]):
        dp, dq = _cross(a, b, p), _cross(a, b, q)
        keep_p = dp >= 0 if inside else dp <= 0
        keep_q = dq >= 0 if inside else dq <= 0
        if keep_p:
            result.append(p)
        if keep_p != keep_q:
            t = dp / (dp - dq)
            result.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
    return result


def _area(poly):
    return abs(sum(p[0] * q[1] - p[1] * q[0]
                   for p, q in zip(poly, poly[1:] + poly[:1]))) / 2


def _back_coverage(source, patch, wall, anchor, normal, tangent, vertical):
    """Measure covered back area using the union of actual wall triangles.

    Polygon subtraction preserves holes and does not double-count overlaps.
    No raster/grid samples or convex hull can fill an unwitnessed wall region.
    Work/fragment exhaustion rejects; area guard is only double precision noise.
    """
    project = lambda p: (float((p - anchor).dot(tangent)),
                         float((p - anchor).dot(vertical)))
    cover = []
    for index, tri in enumerate(wall.tris):
        vertices = [wall.verts[i] for i in tri]
        if (wall.surface_normal_at(index).cross(normal).length > PARALLEL_SINE or
                any(abs((v - anchor).dot(normal)) > GEOMETRY_GUARD for v in vertices)):
            continue
        polygon = [project(v) for v in vertices]
        if _cross(*polygon) < 0:
            polygon.reverse()
        cover.append(polygon)
    work = 0
    total_area = uncovered_area = 0.
    for index in patch:
        polygon = [project(source.verts[i]) for i in source.tris[index]]
        total_area += _area(polygon)
        noise = max(1e-12, _area(polygon) * 1e-10)
        fragments = [polygon]
        for triangle in cover:
            remainder = []
            for fragment in fragments:
                work += 1
                if work > COVERAGE_WORK_LIMIT:
                    return None
                # The outside of each edge survives; only the inside proceeds
                # to the next edge. The final inside is covered and discarded.
                inside = fragment
                for a, b in zip(triangle, triangle[1:] + triangle[:1]):
                    outside = _clip_halfplane(inside, a, b, False)
                    if len(outside) >= 3 and _area(outside) > noise:
                        remainder.append(outside)
                        if len(remainder) > COVERAGE_FRAGMENT_LIMIT:
                            return None
                    inside = _clip_halfplane(inside, a, b, True)
                    if len(inside) < 3:
                        break
            fragments = remainder
            if len(fragments) > COVERAGE_FRAGMENT_LIMIT:
                return None
            if not fragments:
                break
        uncovered_area += sum(_area(fragment) for fragment in fragments)
    return max(0., 1. - uncovered_area / total_area) if total_area else None


def find_flush_wall_contact(source, wall, tolerance):
    """Return a distributed, near-parallel flat-back witness, or None.

    At least 80% of the real flat back area must contact actual wall triangles.
    Multiple real near contacts must span >=80% in both tangent directions.
    Small wall holes are allowed; a sparse fabricated wall is insufficient.
    Thin back rings are allowed: projected rectangle area is diagnostic only.
    All object vertices must lie on the same wall side within tolerance. Budgets
    fail closed, without accepting a sampled subset of the back patch.
    Caller must supply a legitimate scene Wall* root and declared mount intent.
    """
    from mathutils import Vector

    if (not 0 < tolerance <= .01 or
            max(len(source.tris), len(wall.tris)) > FACE_LIMIT or
            max(len(source.verts), len(wall.verts)) > VERTEX_LIMIT):
        return None
    tol = tolerance + GEOMETRY_GUARD
    if any(source.bounds[0][k] > wall.bounds[1][k] + tol or
           source.bounds[1][k] < wall.bounds[0][k] - tol for k in range(3)):
        return None
    tried = set()
    candidates = 0
    for tri in source.tris:
        a, b, c = [source.verts[i] for i in tri]
        back_normal = (b - a).cross(c - a).normalized()
        if abs(back_normal.z) > .05:
            continue
        center = (a + b + c) / 3
        near = wall.bvh.find_nearest(center)
        if not near or near[0] is None or near[3] > tol:
            continue
        anchor = near[0]
        normal = wall.surface_normal_at(near[2])
        if abs(normal.z) > .05 or normal.cross(back_normal).length > PARALLEL_SINE:
            continue
        distances = [(v - anchor).dot(normal) for v in source.verts]
        if max(distances) < -min(distances):
            normal = -normal
            distances = [-d for d in distances]
        # A wall sheet through the object, or contact to its front, is no back.
        if min(distances) < -tol or abs(min(distances)) > tol:
            continue
        back = min(v.dot(normal) for v in source.verts)
        if any(abs(v.dot(normal) - back) > GEOMETRY_GUARD for v in (a, b, c)):
            continue
        key = tuple(round(float(x), 6) for x in normal) + (round(float(back), 6),)
        if key in tried:
            continue
        candidates += 1
        if candidates > CANDIDATE_LIMIT:
            return None
        tried.add(key)
        patch, points, area = [], [], 0.
        for index, face in enumerate(source.tris):
            vertices = [source.verts[i] for i in face]
            if any(abs(v.dot(normal) - back) > GEOMETRY_GUARD for v in vertices):
                continue
            x, y, z = vertices
            cross = (y - x).cross(z - x)
            if cross.normalized().cross(normal).length > PARALLEL_SINE:
                continue
            patch.append(index)
            area += abs(cross.dot(normal)) / 2
            points.extend(vertices)
            points.append((x + y + z) / 3)
            points.extend((x * .6 + y * .2 + z * .2,
                           x * .2 + y * .6 + z * .2,
                           x * .2 + y * .2 + z * .6))
        tangent = Vector((0, 0, 1)).cross(normal).normalized()
        vertical = normal.cross(tangent).normalized()
        spans = []
        for axis in (tangent, vertical):
            full = [v.dot(axis) for v in source.verts]
            part = [v.dot(axis) for v in points]
            span = max(full) - min(full)
            if span <= 2 * tol or max(part) - min(part) < .8 * span:
                break
            spans.append(span)
        if len(spans) != 2 or area <= GEOMETRY_GUARD * GEOMETRY_GUARD:
            continue
        witnesses = {}
        max_gap = 0.
        for point in points:
            hit = wall.bvh.find_nearest(point)
            if (not hit or hit[0] is None or hit[3] > tol or
                    abs((hit[0] - anchor).dot(normal)) > GEOMETRY_GUARD or
                    wall.surface_normal_at(hit[2]).cross(normal).length > PARALLEL_SINE):
                continue
            witnesses[tuple(float(x) for x in point)] = list(hit[0])
            max_gap = max(max_gap, float(hit[3]))
        coverage = _back_coverage(source, patch, wall, anchor, normal, tangent, vertical)
        contact_points = [Vector(p) for p in witnesses]
        distributed = len(contact_points) >= 4 and all(
            max(p.dot(axis) for p in contact_points) - min(p.dot(axis) for p in contact_points)
            >= .8 * span for axis, span in zip((tangent, vertical), spans))
        if distributed and coverage is not None and coverage >= .8:
            return {'method': 'distributed_flat_back_wall_contact',
                        'coverage_method': 'actual_wall_triangle_union_subtraction',
                        'contact_count': len(witnesses),
                        'contacts': list(witnesses.values()),
                        'back_patch_triangles': len(patch), 'back_patch_area_m2': area,
                        'projected_coverage': area / (spans[0] * spans[1]),
                        'wall_covered_back_fraction': coverage,
                        'max_gap_m': max_gap, 'tolerance_m': tolerance,
                        'numerical_guard_m': GEOMETRY_GUARD,
                        'wall_normal': list(normal)}
    return None
