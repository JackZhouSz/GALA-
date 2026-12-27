"""Whole-item material burial, independent of contact depth and mesh winding.

A target may have both closed material and unrelated open decorations. Nested
closed shells alternate solid and air. Do not interpret an object's bounding
box, a single ray, or the absence of triangle crossings as material.
"""
from copy import copy
from math import ceil

from mathutils import Vector

from .physics_geometry import RAY_DIRECTIONS

EPS = 2e-6
REVIEW = 'cm_partial_material_burial'
CONFIRMED = 'cm_closed_component_burial'


def _encloses(bounds, inner, slack):
    lo, hi = bounds
    return all(lo[k] <= inner[0][k] + slack[k] and
               hi[k] >= inner[1][k] - slack[k] for k in range(3))


def _local_shells(target, bounds):
    """All possible parents of a relevant shell must also overlap the query."""
    lo, hi = bounds
    relevant = []
    for i, c in enumerate(target.components):
        a, b = c['bounds']
        if any(a[k] > hi[k] or b[k] < lo[k] for k in range(3)):
            continue
        relevant.append(i)
    if len(relevant) == len(target.components):
        return target, relevant
    local = copy(target)
    local.components = [target.components[i] for i in relevant]
    local._component_parents = None
    return local, relevant


def _samples(source):
    # Sample actual triangles as well as vertices. Densely subdividing an
    # isolated corner must not by itself certify a fully embedded object.
    verts, faces = source.verts, source.tris
    for i in range(0, len(verts), max(1, ceil(len(verts)/96))):
        yield Vector(verts[i])
    for i in range(0, len(faces), max(1, ceil(len(faces)/96))):
        a, b, c = faces[i]
        yield (Vector(verts[a])+Vector(verts[b])+Vector(verts[c]))/3.0


def material_burial(source, target, tolerance=.01, *, axis_scale=(1., 1., 1.)):
    """Return evidence or None (no positive finding, never a clearance).

    The batch caller may apply the inverse target transform to both meshes.
    Axis scales then convert metre guards into local bounds; all containment
    tests remain geometric. Any candidate is checked again in world space.
    """
    scale = [abs(s) for s in axis_scale]
    if not min(scale) > 1.e-10 or not len(source.tris):
        return None
    slack = [(tolerance+EPS)/s for s in scale]
    if not _encloses(target.bounds, source.bounds, slack):
        return None
    shells, indices = _local_shells(target, source.bounds)
    closed = [j for j, c in enumerate(shells.components) if c['closed']]
    eligible = [j for j in closed if
                _encloses(shells.components[j]['bounds'], source.bounds, slack)]
    if not eligible:
        return None
    parents = shells._nesting() if len(closed) > 1 else {}
    roots = {}
    for j in closed:
        root = j
        while root in parents:
            root = parents[root]
        roots[j] = root
    # Only classify against a single connected volume with its own voids.
    # Other distinct solids can overlap it, but cannot cancel it by parity.
    partial = None
    for root in sorted({roots[j] for j in eligible}):
        group = [j for j in closed if roots[j] == root]
        outer = shells.components[root]
        if not _encloses(outer['bounds'], source.bounds, slack):
            continue
        def inside(p):
            count = 0
            for j in group:
                c = shells.components[j]
                lo, hi = c['bounds']
                if any(p[k] < lo[k] or p[k] > hi[k] for k in range(3)):
                    continue
                close = c['bvh'].find_nearest(p, EPS/min(scale))
                if close[0] is not None:
                    return False
                result = shells._component_contains(j, p)
                if result is None:
                    return False
                count += int(result)
            return count % 2 == 1

        points = list(_samples(source))
        # Early rejection is one-sided: no decision overrides the normal
        # collision path unless the material test supplies its own evidence.
        limit = len(points)//5
        n = 0
        witness = None
        for i, point in enumerate(points):
            if inside(point):
                n += 1
                if witness is None:
                    witness = point
            if i+1-n > limit:
                break
        if not n or n < len(points)-limit:
            continue
        record = dict(source=source.name, target=target.name,
                      point=list(witness), target_component=indices[root],
                      nested_shells=len(group)-1, inside_samples=n,
                      tested_samples=len(points), ray_count=len(RAY_DIRECTIONS))
        # Check the complete boundary, including every cavity. At least one
        # strict interior witness per connected source surface is necessary.
        disjoint = all(not source.bvh.overlap(shells.components[j]['bvh']) for j in group)
        record['boundaries_disjoint'] = disjoint
        # Unclosed inner liners can be damaged cavity walls. Never promote
        # these cases to a hard penetration on the outer shell alone.
        liner = any(not c['closed'] and
                    _encloses(c['bounds'], source.bounds, slack) and
                    _encloses(outer['bounds'], c['bounds'], slack)
                    for c in shells.components)
        if (disjoint and not liner and n == len(points)
                and _encloses(outer['bounds'], source.bounds, [EPS/s for s in scale])
                and all(inside(source.verts[c['vertices'][0]]) for c in source.components)):
            return dict(record, status='penetration', method=CONFIRMED,
                        component_interiors_verified=True)
        if partial is None or liner:
            partial = dict(record, status='unresolved', method=REVIEW,
                           possible_open_liner=liner, reason='verify_material_boundary')
    return partial
