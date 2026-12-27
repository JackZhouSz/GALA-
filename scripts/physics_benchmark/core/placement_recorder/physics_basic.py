"""Centimetre inspection shared by the Blender exporter and batch checkers.

Use the already evaluated world meshes. Nothing in this module edits an asset,
looks up a past scene verdict or presumes that a review will be favourable.
"""
import math
import re
from collections import defaultdict
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .physics_policy import classify_report
from .physics_support import _reaction, _plane_normal, gravity_contact, MIN_GRAVITY_NORMAL_Z
from .physics_wall_attachment import find_flush_wall_contact, infer_wall_mount_kind

FIELDS = ('penetration_pairs', 'floating', 'unstable_support', 'out_of_bounds',
          'below_floor', 'unresolved')
# Numerical guard for single-precision world-space coordinates, in metres.
EPS = 1e-6
_DOWN = Vector((0, 0, -1))
_UP = Vector((0, 0, 1))
_SOFT = re.compile(r'\b(?:carpets?|rugs?|floor mats?|doormats?|tarps?|tarpaulins?|pillows?|cushions?)\b|地毯|地垫|篷布|靠枕')
_HANGING = re.compile(r'\b(?:chandeliers?|ceiling|pendant|overhead|hanging lamp|hanging light)\b|吊灯|顶灯|吊扇')
_WALL = re.compile(r'\b(?:wall mounted|framed art|picture frame|paper holder|wall shelf|'
                   r'light switch|wall clock|shower system|wall outlet|wall hanging)\b|壁挂|壁画|墙画')
_CONTACT_REASONS = {'proximity_sampling_incomplete', 'side_contact', 'attachment_ambiguity',
                    'ambiguous_support_normal', 'missing_bottom_samples'}
_PAIR_REASONS = {'unresolved_cm_review', 'open_material_interior_unverified',
                 'open_mesh_contact_or_crossing', 'indeterminate_material_query'}


def _label(obj):
    fields = ('short_desc', 'category', 'asset_name', 'label', 'jid')
    text = ' '.join(str(obj.get(f) or '') for f in fields) + ' ' + obj.name
    return re.sub('[^a-z0-9\u4e00-\u9fff]+', ' ', re.sub('([a-z])([A-Z])', r'\1 \2', text).lower())


def _height(structures, meshes):
    # A real ceiling takes precedence over wall tops. Do not assume a room
    # height for outdoor scenes or an object omitted by the caller.
    if 'Ceiling' in structures and 'Ceiling' in meshes:
        return meshes['Ceiling'].bounds[0].z, 'Ceiling'
    if 'Wall_Back' in structures and 'Wall_Back' in meshes:
        return meshes['Wall_Back'].bounds[1].z, 'Wall_Back'
    return None, None


def _vertical_gaps(mesh, tol):
    # Each connected triangle component projects to one continuous Z interval.
    # Merging the intervals is equivalent to scanning all triangle edge spans.
    parts = sorted((c['bounds'][0].z, c['bounds'][1].z, i)
                   for i, c in enumerate(mesh.components))
    if not parts:
        return
    top = parts[0][1]
    for low, high, index in parts[1:]:
        if low - top > tol + EPS:
            yield top, low, index
        top = max(top, high)


def _ceiling_witness(mesh, ceiling, height, tolerance):
    if height is None or abs(mesh.bounds[1].z - height) > tolerance + EPS:
        return None
    # Never infer contact over a hole in an actual structural ceiling.
    for v in mesh.verts:
        if v.z < height - tolerance - EPS:
            continue
        if ceiling is not None:
            hit = ceiling.bvh.find_nearest(v, tolerance + EPS)
            if hit[0] is None or abs(hit[0].z - height) > tolerance + EPS:
                continue
        return {'point': list(v), 'plane_z': height, 'gap_m': height - v.z}
    return None


def _mount(obj, mesh, label, roots, meshes, height, height_source, tol):
    if _HANGING.search(label) and not re.search(r'\b(?:pendant necklace|floor lamp)\b', label):
        witness = _ceiling_witness(mesh, meshes.get('Ceiling'), height, tol)
        if witness is not None:
            return height_source, 'ceiling_contact', witness
    meta = {key: obj.get(key) for key in ('short_desc', 'category', 'mount_intent', 'physics_mount_kind')}
    if not infer_wall_mount_kind(meta) and not _WALL.search(label):
        return None
    matches = []
    for name in sorted(roots):
        if name.startswith('Wall_'):
            witness = find_flush_wall_contact(mesh, meshes[name], tol)
            if witness is not None:
                matches.append((name, 'flush_wall_mount', witness))
    return matches[0] if len(matches) == 1 else None


def _lower_points(mesh):
    lo, hi = mesh.bounds
    # Probe the actual underside, including thin legs and recessed tabletops.
    # Grid points alone never certify support.
    band = min(.08, .45 * (hi.z - lo.z))
    for x in range(1, 18):
        for y in range(1, 18):
            start = Vector((lo.x + x * (hi.x - lo.x) / 18,
                            lo.y + y * (hi.y - lo.y) / 18, lo.z - .001))
            point = mesh.bvh.ray_cast(start, _UP, band + .001 + EPS)[0]
            if point is not None:
                yield point
    limit = max(1, len(mesh.verts) // 256)
    for point in mesh.verts[::limit]:
        if point.z <= lo.z + .009:
            yield point


def _probe_support(mesh, target, floor, tol, press):
    lo, hi = mesh.bounds
    a, b = target.bounds
    if (b.z < lo.z - tol - EPS or a.z >= hi.z - EPS or
            any(b[k] < lo[k] or a[k] > hi[k] for k in (0, 1))):
        return None
    if not floor and a.z >= lo.z - EPS:
        return None
    plane = _plane_normal(target) if floor and not target.material_closed else None
    for point in _lower_points(mesh):
        start = point + _UP * (press + EPS)
        hit, _, index, _ = target.bvh.ray_cast(start, _DOWN, press + tol + 2 * EPS)
        if hit is None or hi.z <= hit.z + EPS:
            continue
        gap = point.z - hit.z
        if not -press - EPS <= gap <= tol + EPS:
            continue
        nz = _reaction(target, index, hit, point + _UP * 1e-7, plane,
                       press if floor else None, hi.z)
        if gravity_contact(nz, gap, press, tol):
            return dict(point=list(point), support_point=list(hit),
                        gap_m=gap, upward_normal_z=float(nz))
    return None


def _resolve_support(op, report, objects, meshes, labels, height, source, details):
    ev = report['support_evidence']
    roots = set(report['checked_structures']) & meshes.keys()
    paths = {n: [n] for n in roots}
    waiting = set(ev) & meshes.keys()
    for name in sorted(waiting):
        e = ev[name]
        if e['rooted'] and e['root_path'] and e['root_path'][-1] in roots:
            paths[name] = e['root_path']
    waiting.difference_update(paths)
    new = {}
    probes = {}
    while waiting:
        added = {}
        for name in sorted(waiting):
            e = ev[name]
            # Conflicting intent, missing geometry and failed explicit
            # attachment checks are not resolved by a nearby surface.
            if e.get('reason') not in _CONTACT_REASONS | {
                'no_upward_support', 'unrooted_support', 'centroid_outside_support_hull'}:
                continue
            mesh = meshes[name]
            # Reuse actual upward reactions even if the centroid is outside
            # the contact hull. The supporting object must itself be rooted.
            options = [n for n in e['supports'] if n in paths and e['contacts'].get(n)
                       and (n in roots or meshes[n].bounds[0].z < mesh.bounds[0].z - EPS)]
            anchor = None
            if options:
                anchor = (min(options, key=lambda n: (len(paths[n]), n)), 'rooted_contact', None)
            if not anchor:
                anchor = _mount(objects[name], mesh, labels[name], roots, meshes,
                                height, source, op.WALL_CONTACT_TOL)
            if not anchor:
                for n in sorted(paths, key=lambda n: (n != 'Floor', n)):
                    if n in roots and n != 'Floor':
                        continue
                    key = (name, n)
                    if key not in probes:
                        probes[key] = _probe_support(mesh, meshes[n], n == 'Floor',
                                                      op.FLOATING_TOL, op.FLOOR_PENETRATION_TOL)
                    if probes[key]:
                        anchor = (n, 'underside_ray', probes[key])
                        break
            if not anchor:
                continue
            n, reason, witness = anchor
            attached = reason in ('ceiling_contact', 'flush_wall_mount')
            updated = dict(e, status='attached' if attached else 'supported', reason=reason,
                           rooted=True, root_path=[name] + paths[n])
            if attached:
                updated.update(attachment_target=n, attachment_contact=True, attachment_source=reason)
            else:
                contacts = dict(e['contacts'])
                if witness:
                    contacts[n] = [witness['support_point'][:2]]
                parents = sorted(set(contacts) & paths.keys())
                updated.update(contacts=contacts, supports=sorted(contacts), rooted_supports=parents,
                               rooted_contact_count=sum(len(contacts[h]) for h in parents),
                               contact_count=sum(map(len, contacts.values())))
            new[name] = updated
            added[name] = updated['root_path']
            details['supports'][name] = dict(method=reason, target=n, witness=witness,
                                            path=updated['root_path'], original_reason=e['reason'])
        if not added:
            break
        paths.update(added)
        waiting.difference_update(added)
    report['native']['support_evidence'] = {n: ev[n] for n in new}
    report['support_evidence'] = {**ev, **new}
    for field in ('floating', 'unstable_support'):
        report[field] = [n for n in report[field] if n not in new]
    report['unresolved'] = [u for u in report['unresolved'] if not (
        u['reason'] in _CONTACT_REASONS and len(u['names']) == 1 and u['names'][0] in new)]


def _separates(moving, other, direction, tol):
    delta = Vector(direction) * tol
    trial = BVHTree.FromPolygons([v + delta for v in moving.verts],
                                 moving.tris, all_triangles=True)
    return not trial.overlap(other.bvh)


def _contact_proof(a, b, entry, ev, tol, roots):
    """A genuine support or a complete separating projection is required.

    A short translation alone could pass right through a thin plate. AABB
    containment or an empty BVH overlap alone cannot establish a cavity.
    """
    method = entry['method']
    if method not in _PAIR_REASONS:
        return None
    for mesh in (a, b):
        if mesh.name not in roots and not ev.get(mesh.name, {}).get('rooted'):
            return None
        if min(mesh.bounds[1][k] - mesh.bounds[0][k] for k in range(3)) <= tol + EPS:
            return None
    supported = None
    for upper, lower in ((a, b), (b, a)):
        if lower.name in ev.get(upper.name, {}).get('rooted_supports', ()):
            supported = (upper, lower)
            break
    hits = a.bvh.overlap(b.bvh)
    if not hits:
        if supported and method in ('open_material_interior_unverified', 'open_mesh_contact_or_crossing'):
            return dict(method='supported_open_cavity', surface_crossings=0,
                        supported=supported[0].name, support=supported[1].name)
        # Indeterminate material or enclosed shells are not cleared here.
        if method != 'unresolved_cm_review':
            return None
    cm = entry.get('cm_evidence', {})
    strict = entry.get('strict_evidence', {})
    if method == 'unresolved_cm_review' and cm.get('status') != 'no_penetration_observed':
        return None
    if method == 'unresolved_cm_review' and strict.get('method') in (
            'cm_closed_component_burial', 'cm_complete_material_traversal'):
        return None
    if not hits and supported and strict.get('status') == 'no_penetration_observed':
        projection = strict.get('separation', {})
        if projection.get('all_components_checked') or projection.get('all_mesh_vertices_projected'):
            return dict(method='supported_separate_surfaces', surface_crossings=0,
                        supported=supported[0].name, support=supported[1].name)
    if supported and hits:
        if method in ('open_material_interior_unverified', 'indeterminate_material_query'):
            return None
        upper, lower = supported
        if _separates(upper, lower, (0, 0, 1), tol + EPS):
            return dict(method='supported_vertical_clearance', surface_crossings=len(hits),
                        supported=upper.name, support=lower.name, shift_m=tol + EPS)
    # For lateral contact use the full vertex projection, not the overlap box.
    sep = cm.get('separation', {})
    if (sep.get('all_mesh_vertices_projected') and
            sep.get('signed_gap_m', -math.inf) >= -tol - EPS and
            all(max(q) - min(q) > tol + EPS for q in
                (sep['a_projection_m'], sep['b_projection_m']))):
        return dict(method='full_projection_clearance', separation=sep)
    if hits and method == 'unresolved_cm_review' and any(n in roots for n in (a.name, b.name)):
        item, wall = (b, a) if a.name in roots else (a, b)
        if wall.name.startswith('Wall_'):
            for axis in ((1,0,0), (-1,0,0), (0,1,0), (0,-1,0)):
                if _separates(item, wall, axis, tol + EPS):
                    return dict(method='wall_clearance', axis=list(axis), shift_m=tol + EPS)
    return None


def _crossing_needs_review(a, b, entry, tolerance):
    # A native projection may separate different components along different
    # directions. For deep overlap in all three axes, also test whether the
    # whole object can clear the actual crossing with a single small shift.
    if entry['status'] != 'no_penetration_observed':
        return False
    if entry['method'] in ('actual_vertex_separating_projection',
                           'cm_shallow_translation_certificate'):
        return False
    if min(min(a.bounds[1][k], b.bounds[1][k]) - max(a.bounds[0][k], b.bounds[0][k])
           for k in range(3)) <= tolerance + EPS:
        return False
    if not a.bvh.overlap(b.bvh):
        return False
    if len(a.tris) > len(b.tris):
        a, b = b, a
    for axis in ((0,0,1), (0,0,-1), (1,0,0), (-1,0,0), (0,1,0), (0,-1,0)):
        if _separates(a, b, axis, tolerance + EPS):
            return False
    return True


def assess(op, report, assets, meshes):
    """Produce one effective report for export, tuple adapters and the QC CLI."""
    raw = {k: report[k] for k in (*FIELDS, 'decision', 'eligible_for_automatic_acceptance')}
    report['native'] = raw
    details = {'supports': {}, 'contacts': [], 'vertical_gaps': [], 'duplicates': []}
    report['basic_physics'] = details
    obj = {o.name: o for o in assets}
    labels = {n: _label(o) for n, o in obj.items()}
    roots = set(report['checked_structures'])
    height, source = _height(roots, meshes)
    details.update(ceiling_z=height, ceiling_source=source)
    _resolve_support(op, report, obj, meshes, labels, height, source, details)
    tol = op.PENETRATION_TOL
    ev = report['support_evidence']
    pairs, proved, crossings = [], set(), []
    for entry in report['pair_evidence']:
        a, b = entry['names']
        if entry['status'] == 'unresolved':
            proof = _contact_proof(meshes[a], meshes[b], entry, ev, tol, roots)
            if proof:
                details['contacts'].append(dict(names=[a, b], **proof))
                proved.add((frozenset((a, b)), entry['method']))
                entry = dict(entry, status='no_penetration_observed', native_status=entry['status'],
                             native_method=entry['method'], method=proof['method'], basic_evidence=proof)
        elif not roots.intersection((a, b)) and _crossing_needs_review(
                meshes[a], meshes[b], entry, tol):
            crossings.append(dict(names=[a, b], reason='persistent_mesh_crossing'))
        pairs.append(entry)
    report['pair_evidence'] = pairs
    pending = [u for u in report['unresolved'] if
               (frozenset(u['names']), u['reason']) not in proved]
    pending.extend(crossings)
    if not obj:
        pending.append(dict(names=[], reason='no_assets_checked'))
    hard = []
    methods = {frozenset(e['names']): e['method'] for e in pairs}
    for a, b in raw['penetration_pairs']:
        if (any(_SOFT.search(labels.get(n, '')) for n in (a, b))
                and not roots.intersection((a, b))
                and methods.get(frozenset((a, b))) not in
                ('cm_closed_component_burial', 'cm_complete_material_traversal')):
            pending.append({'names': [a, b], 'reason': 'soft_contact_review'})
        else:
            hard.append((a, b))
    report['penetration_pairs'] = hard
    groups = defaultdict(list)
    report['out_of_bounds'] = list(raw['out_of_bounds'])
    for name in sorted(obj.keys() & meshes.keys()):
        mesh = meshes[name]
        if height is not None and mesh.bounds[1].z > height + op.BOUNDARY_MARGIN + EPS:
            if not any(n == name for n, depth in report['out_of_bounds']):
                report['out_of_bounds'].append((name, mesh.bounds[1].z - height))
            details.setdefault('above_ceiling', {})[name] = mesh.bounds[1].z - height
        for low, high, index in _vertical_gaps(mesh, op.FLOATING_TOL):
            info = dict(name=name, gap_m=high-low, lower_top_z=low,
                        upper_bottom_z=high, first_upper_component=index)
            details['vertical_gaps'].append(info)
            # Disconnected pieces can be wall or ceiling mounted, but require
            # positive evidence for the separate part before any exemption.
            component = mesh.components[index]
            for target in sorted(roots):
                if target not in meshes or not target.startswith('Wall_'):
                    continue
                wall = meshes[target]
                if any(component['bounds'][0][j] > wall.bounds[1][j] + op.WALL_CONTACT_TOL
                       or wall.bounds[0][j] > component['bounds'][1][j] + op.WALL_CONTACT_TOL
                       for j in range(3)):
                    continue
                verts = component['vertices']
                for vertex in verts[::max(1, len(verts) // 128)]:
                    near = wall.bvh.find_nearest(mesh.verts[vertex], op.WALL_CONTACT_TOL + EPS)
                    if near[0] is not None:
                        info.update(wall=target, wall_distance_m=float(near[3]))
                        break
                if 'wall' in info:
                    break
            if height is not None:
                info['top_to_ceiling_m'] = height - component['bounds'][1].z
            pending.append(dict(names=[name], reason='internal_vertical_gap', **info))
        jid = obj[name].get('jid')
        if not isinstance(jid, str) or not jid:
            continue
        key = (jid, len(mesh.verts), len(mesh.tris), tuple(mesh.bounds[0]), tuple(mesh.bounds[1]))
        for other in groups[key]:
            if (mesh.tris == other.tris and
                    all(tuple(x) == tuple(y) for x, y in zip(mesh.verts, other.verts))):
                details['duplicates'].append([other.name, name])
                if not any(set(q) == {name, other.name} for q in hard):
                    hard.append((other.name, name))
                break
        groups[key].append(mesh)
    report['unresolved'] = pending
    report['numeric_contract'].update(gravity_min_normal_z=MIN_GRAVITY_NORMAL_Z,
                                      stability_required=False, internal_gap_m=op.FLOATING_TOL,
                                      height_margin_m=op.BOUNDARY_MARGIN)
    report['eligible_for_automatic_acceptance'] = not any(report[k] for k in FIELDS)
    report['decision'] = classify_report(report)
    return report
