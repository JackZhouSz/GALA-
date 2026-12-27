"""Explicit collision profiles for world-space geometry in metres.

Centimeter guards are ported from cm_profile V2 (2026-10-16.2). This module
never changes checker functions or operator thresholds. Legacy material-group
recursion remains inside physics_geometry. MeshGeometry owns its lazy geometry
caches; pair evidence is computed afresh and never shared between calls.
"""
from . import physics_geometry
from .physics_burial import material_burial

STRICT_TOL = .002
EPS = 2e-6
GUARD_WORK_LIMIT = 4096
VERSION = '2026-10-16.2'


def _guard(a, b):
    """Actual material tests; bounds never constitute positive evidence."""
    work = 0
    complete = True
    for source, target in ((a,b), (b,a)):
        groups = target.material_groups()
        if len(groups) > 32:
            return None, False
        for solid in groups:
            if not solid.material_closed:
                continue
            for component in source.components:
                ids = component['vertices']
                work += len(ids)
                if work > GUARD_WORK_LIMIT:
                    return None, False
                states = [solid.contains(source.verts[i], clearance=EPS) for i in ids]
                if any(s is None for s in states):
                    return None, False
                if component['closed'] and states and all(s is True for s in states):
                    # Disjoint actual boundaries + an interior point of connected
                    # closed boundary certifies burial; vertices alone do not.
                    if not component['bvh'].overlap(solid.bvh):
                        return {'status':'penetration', 'method':'cm_closed_component_burial',
                                'source':source.name, 'target':target.name,
                                'point':list(source.verts[ids[0]]),
                                'all_component_vertices_inside':True,
                                'boundaries_disjoint':True}, True
                edges = {tuple(sorted((t[i], t[(i+1)%3])))
                         for fi in component['faces'] for t in [source.tris[fi]] for i in range(3)}
                work += len(edges)
                if work > GUARD_WORK_LIMIT:
                    return None, False
                state = dict(zip(ids, states))
                for i,j in edges:
                    if state[i] is not False or state[j] is not False:
                        continue
                    p,q = source.verts[i], source.verts[j]
                    delta = q-p; length = delta.length
                    if length <= 4*EPS:
                        continue
                    direction = delta/length
                    hit, _, entry_index, distance = solid.bvh.ray_cast(p, direction, length)
                    if hit is None or distance <= EPS:
                        continue
                    origin = hit + direction*EPS
                    exit_hit, _, exit_index, exit_distance = solid.bvh.ray_cast(origin, direction, length-distance-EPS)
                    if exit_hit is None or exit_distance <= 2*EPS or (q-exit_hit).length <= EPS:
                        continue
                    entry_normal = solid.normal_at(entry_index)
                    exit_normal = solid.normal_at(exit_index)
                    middle = (hit+exit_hit)/2
                    inside = solid.contains(middle, clearance=EPS)
                    if inside is None:
                        complete = False
                        continue
                    if inside is not True:
                        continue
                    # An actual thin-material segment with outward endpoints
                    # must not become cm-clear just because its faces taper.
                    if entry_normal is None or exit_normal is None:
                        complete = False
                        continue
                    thickness = (exit_hit-hit).dot(exit_normal)
                    entry_spacing = (hit-exit_hit).dot(entry_normal)
                    outward = ((p-hit).dot(entry_normal) > EPS
                               and (q-exit_hit).dot(exit_normal) > EPS)
                    thin = (EPS < thickness <= .01 + EPS
                            and EPS < entry_spacing <= .01 + EPS)
                    if (entry_normal is None or exit_normal is None
                            or entry_normal.dot(exit_normal) > -.9999
                            or solid.face_component[entry_index] != solid.face_component[exit_index]):
                        if thin and outward and entry_normal.dot(exit_normal) < 0:
                            complete = False
                        continue
                    if (not EPS < thickness <= .01 + EPS
                            or (p-hit).dot(entry_normal) <= EPS
                            or (q-exit_hit).dot(exit_normal) <= EPS):
                        continue
                    if inside is True:
                        return {'status':'penetration', 'method':'cm_complete_material_traversal',
                                'source':source.name, 'target':target.name,
                                'edge_vertex_ids':[i,j], 'entry':list(hit), 'exit':list(exit_hit),
                                'interior_point':list(middle), 'opposite_face_normals':[list(entry_normal),list(exit_normal)],
                                'same_closed_component':True, 'plate_thickness_m':thickness}, True
    if not (a.material_closed and b.material_closed):
        overlaps = a.bvh.overlap(b.bvh)
        if len(overlaps) > 256:
            return None, False
        for ia, ib in overlaps:
            crossing = physics_geometry._transverse_crossing(a,ia,b,ib,EPS)
            if crossing is not None:
                # Surface crossing alone also occurs in a 9mm shallow inset.
                # Retain the existing thin-sheet case only with an actual
                # planar sheet and a thin closed object on BOTH sides.
                for sheet, face, solid in ((a,ia,b),(b,ib,a)):
                    if sheet.material_closed or not solid.material_closed:
                        continue
                    normal = sheet.surface_normal_at(face)
                    origin = sheet.verts[sheet.tris[face][0]]
                    if any(abs((v-origin).dot(normal)) > EPS for v in sheet.verts):
                        continue
                    distances = [(v-origin).dot(normal) for v in solid.verts]
                    lo, hi = min(distances), max(distances)
                    if lo < -EPS and hi > EPS and hi-lo <= .01 + EPS:
                        return {'status':'penetration', 'method':'cm_transverse_surface_crossing',
                                'surface_witness':crossing, 'planar_sheet':sheet.name,
                                'straddling_solid':solid.name,
                                'solid_normal_span_m':hi-lo}, True
                complete = False
    return None, complete


def _complete_strict_component_disjoint(evidence):
    """Only exhaustive strict component bounds separation may skip guards.

    Zero projected pairs means every complete component pair was rejected by
    strict bounds separation, before any tolerance projection. A centimetre
    component projection is insufficient for thin-material traversal.
    """
    proof = evidence.get('separation', {})
    return (evidence.get('method') == 'actual_component_separating_projections'
            and proof.get('all_components_checked') is True
            and proof.get('projected_component_pairs') == 0
            and type(proof.get('component_pairs')) is int
            and proof['component_pairs'] > 0)


def collision_evidence(a, b, tolerance=.01, *, profile='centimeter'):
    """Return fresh pair evidence without installing patches or changing policy.

    legacy_mm delegates directly with the supplied tolerance (pass .002 for
    the historical millimetre threshold). centimeter preserves the V2 guards
    and unresolved_cm_review outcome when shallow contact cannot be certified.
    Closed-component burial is evaluated before the shallow-contact guards.
    """
    if profile == 'legacy_mm':
        return physics_geometry.collision_evidence(a, b, tolerance=tolerance)
    if profile != 'centimeter':
        raise ValueError('Unknown collision profile: ' + str(profile))

    # Test before shallow projection and before open-material early exits.
    # Partial evidence cannot downgrade a confirmed ordinary penetration.
    partial = None
    for source, target in ((a, b), (b, a)):
        burial = material_burial(source, target, tolerance)
        if burial is not None:
            if burial['status'] == 'penetration':
                return burial
            partial = burial
    # The legacy group split discards an unclosed liner and can then
    # incorrectly treat the entire outer case as filled material.
    if partial is not None and partial['possible_open_liner']:
        return partial
    cm = _centimeter_evidence(a, b, tolerance)
    if partial is not None and cm['status'] != 'penetration':
        return dict(partial, cm_evidence=cm)
    return cm


def _centimeter_evidence(a, b, tolerance):
    cm = physics_geometry.collision_evidence(a, b, tolerance=tolerance)
    if cm['status'] not in ('no_penetration_observed', 'separated'):
        return cm
    if _complete_strict_component_disjoint(cm):
        return cm
    proof = physics_geometry.separating_projection(a, b, EPS)
    if proof is not None and proof['signed_gap_m'] >= -EPS - 2e-7:
        return cm

    guard, complete = _guard(a, b)
    shallow = physics_geometry.separating_projection(a, b, tolerance)
    if guard is not None:
        return dict(guard, cm_evidence=cm)
    if complete and shallow is not None:
        return dict(cm, method='cm_shallow_translation_certificate',
                    separation=shallow, geometric_guards_complete=True,
                    separation_translation_bound_m=max(0., -shallow['signed_gap_m']))

    strict = physics_geometry.collision_evidence(a, b, tolerance=STRICT_TOL)
    if complete and strict['status'] in ('no_penetration_observed', 'separated'):
        return dict(cm, strict_evidence=strict)
    if (strict['status'] == 'penetration'
            and strict['method'] == 'transverse_surface_crossing' and complete):
        return dict(strict, cm_evidence=cm)
    return {'status': 'unresolved', 'method': 'unresolved_cm_review',
            'cm_evidence': cm, 'strict_evidence': strict,
            'geometric_guards_complete': complete,
            'reason': 'shallow_contact_not_certified'}
