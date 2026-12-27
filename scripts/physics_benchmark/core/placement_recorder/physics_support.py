"""Directional, structurally rooted support analysis of world-space meshes.

Geometry extraction and penetration tests belong to the caller.  The centroid
used here is the operator's surface-area approximation, not a mass simulation.

Explicit attachment requires ``physics_attachment_target`` metadata, or an
actual parent together with ``physics_attachment_confirmed``. Ordinary scene
parenting has no physical meaning. Every accepted attachment also needs a near
surface witness and a path to a structural root. Bounded proximity searches
cannot certify absence of contact; relevant incomplete searches are unresolved.
Declared wall mounts may instead use a distributed flush back-patch witness to
a registered scene wall, without connector geometry. Collision checks stay separate.
"""

from collections.abc import Mapping


# Support is measured in world space. A slope of 60 degrees still counts;
# a steep side face must never create a gravity edge. Wall/ceiling mounts
# have separate geometry checks and never use this threshold.
MIN_GRAVITY_NORMAL_Z = 0.5
GRAVITY_EPS = 1e-6


def gravity_contact(nz, gap, press, tol, *, lateral_sq=0.0):
    """Require a signed upward reaction directly below a real underside sample.

    The distance window only applies along gravity. A nearest-point query
    across a horizontal gap cannot substitute for a downward ray.
    """
    return (nz is not None and MIN_GRAVITY_NORMAL_Z - GRAVITY_EPS <= nz <= 1 + GRAVITY_EPS
            and -press - GRAVITY_EPS <= gap <= tol + GRAVITY_EPS
            and lateral_sq <= 1e-10)


PROXIMITY_SAMPLE_LIMIT = 2048
PROXIMITY_COMPONENT_PAIR_LIMIT = 4096
PROXIMITY_FACE_LIMIT = 4096
PROXIMITY_GEOMETRY_GUARD = 1e-6


def _objects(values):
    return list(values.values()) if isinstance(values, Mapping) else list(values)


def _usable(mesh):
    return (mesh is not None and bool(mesh.verts) and bool(mesh.tris)
            and mesh.bvh is not None)


def _near_bounds(a, b, margin):
    amin, amax = a.bounds
    bmin, bmax = b.bounds
    return all(amin[i] <= bmax[i] + margin and
               amax[i] >= bmin[i] - margin for i in range(3))


def _bounds_gap(a, b):
    """Lower bound on distances between points in two containing boxes."""
    import math
    return math.sqrt(sum(max(0., float(a[0][i])-float(b[1][i]),
                              float(b[0][i])-float(a[1][i]))**2
                         for i in range(3)))


def _component_gap(a, b):
    """A separation certificate only; intersecting boxes establish no contact."""
    if len(a.components)*len(b.components) > PROXIMITY_COMPONENT_PAIR_LIMIT:
        return None
    return min(_bounds_gap(ca['bounds'], cb['bounds'])
               for ca in a.components for cb in b.components)


def _proximity_exclusion(source, target, tolerance, support_tolerance, structural):
    """Certify absence of relevant contacts without assuming vertex coverage.

    Every triangle belongs to a component box, so separated component boxes
    bound entire surfaces. Structural surfaces use a wider attachment tolerance:
    when gravity contact is already excluded, nearby faces can be ignored only
    if all have a verified upward reaction (not an attachment/side ambiguity).
    Work limits or unknown face orientation return no certificate.
    """
    gap = _component_gap(source, target)
    if gap is None:
        return None
    if gap > tolerance + PROXIMITY_GEOMETRY_GUARD:
        return {'method': 'component_surface_distance_lower_bound',
                'distance_lower_bound_m': gap, 'tolerance_m': tolerance}
    if (not structural or gap <= support_tolerance + PROXIMITY_GEOMETRY_GUARD
            or len(target.tris)*len(source.components) > PROXIMITY_FACE_LIMIT):
        return None
    from mathutils import Vector
    relevant = 0
    for index, tri in enumerate(target.tris):
        vertices = [target.verts[i] for i in tri]
        bounds = tuple(Vector([fn(v[k] for v in vertices) for k in range(3)])
                       for fn in (min, max))
        if all(_bounds_gap(part['bounds'], bounds) > tolerance + PROXIMITY_GEOMETRY_GUARD
               for part in source.components):
            continue
        relevant += 1
        normal = target.normal_at(index)
        if normal is not None:
            if normal.z < MIN_GRAVITY_NORMAL_Z:
                return None
        else:
            # An open face has no material orientation. A containing box's
            # extreme signed distance certifies ALL source vertices on one side.
            normal = target.surface_normal_at(index)
            lo = sum(float(normal[k])*(float(source.bounds[0][k]) if normal[k]>=0
                                      else float(source.bounds[1][k])) for k in range(3))
            hi = sum(float(normal[k])*(float(source.bounds[1][k]) if normal[k]>=0
                                      else float(source.bounds[0][k])) for k in range(3))
            plane = sum(float(normal[k])*float(vertices[0][k]) for k in range(3))
            if lo > plane + PROXIMITY_GEOMETRY_GUARD:
                nz = normal.z
            elif hi < plane - PROXIMITY_GEOMETRY_GUARD:
                nz = -normal.z
            else:
                return None
            if nz < MIN_GRAVITY_NORMAL_Z:
                return None
    return {'method': 'gravity_gap_and_only_upward_near_faces',
            'distance_lower_bound_m': gap, 'support_tolerance_m': support_tolerance,
            'attachment_tolerance_m': tolerance, 'relevant_triangles': relevant}


def _unique(points):
    return list({tuple(round(float(v), 9) for v in p): p for p in points}.values())


def _sample_bottom_points(op, mesh):
    """Keep real low vertices as well as the sampler's surface witnesses.

    A bounded self-ray can stop on an upper layer instead of reaching the
    bottom. It must not replace an already known lower mesh vertex. Keep the
    existing surface output too: sparse faces need its interior witnesses.
    Every returned point still needs a verified upward, rooted contact.
    """
    surface = op._bottom_surface_samples(mesh.verts, mesh.tris)
    vertices = op._bottom_contact_samples(mesh.verts)
    return _unique(list(surface or []) + list(vertices or []))


def _support_area_ok(points, centroid, margin):
    """Double-precision convex hull of the actual contact coordinates.

    Float32 hull construction can insert a tiny reversed edge between near
    duplicate ray/nearest hits. Such an edge cannot separate the contact set,
    yet can reject even a centroid that is itself a contact. No points are
    rounded or merged by distance, and the existing margin remains unchanged.
    """
    import math
    points = sorted(set((float(p[0]), float(p[1])) for p in points))
    if not points:
        return False
    cx, cy = map(float, centroid)

    def cross(a, b, c):
        return ((b[0] - a[0]) * (c[1] - a[1])
                - (b[1] - a[1]) * (c[0] - a[0]))

    lower, upper = [], []
    for chain, sequence in ((lower, points), (upper, reversed(points))):
        for point in sequence:
            while len(chain) >= 2 and cross(chain[-2], chain[-1], point) <= 0:
                chain.pop()
            chain.append(point)
    hull = lower[:-1] + upper[:-1] if len(points) > 1 else points
    def segment_distance(a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length_sq = dx * dx + dy * dy
        t = max(0., min(1., ((cx - a[0]) * dx + (cy - a[1]) * dy)
                         / length_sq)) if length_sq else 0.
        return math.hypot(cx - a[0] - t * dx, cy - a[1] - t * dy)

    if len(hull) < 3:
        return segment_distance(hull[0], hull[-1]) <= margin
    edges = list(zip(hull, hull[1:] + hull[:1]))
    if all(cross(a, b, (cx, cy)) >= 0 for a, b in edges):
        return True
    return min(segment_distance(a, b) for a, b in edges) <= margin


def _plane_normal(mesh):
    """Only an actual planar structural sheet has an inferred two-sided normal."""
    for a, b, c in mesh.tris:
        normal = (mesh.verts[b] - mesh.verts[a]).cross(mesh.verts[c] - mesh.verts[a])
        if normal.length > 1e-12:
            normal = normal.normalized()
            anchor = mesh.verts[a]
            scale = max(1.0, (mesh.bounds[1] - mesh.bounds[0]).length)
            if all(abs((v - anchor).dot(normal)) <= scale * 1e-7
                   for v in mesh.verts):
                return normal
            return None
    return None


def _reaction(mesh, index, hit, origin, plane, floor_penetration_tolerance=None,
              source_top=None):
    """Return the upward component, or None when orientation is ambiguous."""
    # A registered, horizontal reference Floor bounds the occupied half-space
    # above it. Small tolerated floor overlap must not reverse that reaction.
    # Only real mesh hits reach this branch. No inference for walls, ceilings,
    # curved floors, ordinary open assets, or objects wholly below the floor.
    if (floor_penetration_tolerance is not None and plane is not None
            and abs(plane.z) >= 1.-1e-7 and source_top is not None
            and source_top > hit.z + 1e-7
            and -floor_penetration_tolerance - 1e-7 <= origin.z-hit.z <= 1e-7):
        return abs(plane.z)
    normal = mesh.normal_at(index)
    if normal is not None and normal.length > 1e-12:
        return normal.normalized().z
    if not mesh.material_closed and plane is not None:
        side = (origin - hit).dot(plane)
        if abs(side) > 1e-9:
            return plane.z if side > 0 else -plane.z
    if not mesh.material_closed:
        # Open surfaces are two-sided collision surfaces. The actual lower
        # surface sample and downward ray establish which side bears the item;
        # no closed-volume normal is needed to rest on a real tabletop patch.
        normal = mesh.surface_normal_at(index)
        side = (origin - hit).dot(normal)
        if abs(side) > 1e-9:
            return normal.z if side > 0 else -normal.z
    return None


def _proximity_samples(mesh):
    """Bound nearest-point queries without changing lower-surface sampling."""
    count = len(mesh.verts)
    if count <= PROXIMITY_SAMPLE_LIMIT:
        return mesh.verts, True
    last = count - 1
    return [mesh.verts[i * last // (PROXIMITY_SAMPLE_LIMIT - 1)]
            for i in range(PROXIMITY_SAMPLE_LIMIT)], False


def _touches(source, target, samples, reverse_samples, tolerance, complete):
    if not _near_bounds(source, target, tolerance):
        return False
    # Both directions are needed when a large sparse polygon covers a small
    # attached object.  AABB proximity alone is never attachment evidence.
    for mesh, points in ((target, samples), (source, reverse_samples)):
        for point in points:
            near = mesh.bvh.find_nearest(point)
            if near and near[0] is not None and near[3] <= tolerance:
                return True
    return False if complete else None


def analyze_support(op, context, assets, structures, meshes):
    """Return floating/unstable names, unresolved records and object evidence.

    Edges point from the supported asset to its support.  The fixed point starts
    at supplied structural objects; cycles cannot bootstrap themselves.  Only
    contacts to already stable supports participate in the stability hull.
    """
    from mathutils import Vector
    from .physics_wall_attachment import (MOUNT_KINDS, WALL_LIMIT,
                                          find_flush_wall_contact)

    assets = _objects(assets)
    structures = _objects(structures)
    objects = {obj.name: obj for obj in structures + assets}
    structural = {obj.name for obj in structures}
    asset_names = list(dict.fromkeys(obj.name for obj in assets
                                   if obj.name not in structural))
    floating = []
    unstable = []
    unresolved = []
    evidence = {}
    recorded = set()

    def issue(names, reason):
        names = sorted(set(names))
        key = (tuple(names), reason)
        if key not in recorded:
            recorded.add(key)
            unresolved.append({'names': names, 'reason': reason})

    contact_tol = float(op.FLOATING_TOL)
    press = float(op.FLOOR_PENETRATION_TOL)
    wall_tol = float(op.WALL_CONTACT_TOL)
    margin = float(op.SUPPORT_MARGIN)
    epsilon = 1e-4
    down = Vector((0.0, 0.0, -1.0))
    usable = {name: meshes[name] for name in objects if _usable(meshes.get(name))}
    roots = structural.intersection(usable)
    wall_roots = sorted(name for name in roots.intersection(op.get_struct_names())
                        if name.startswith('Wall') and
                        context.scene.objects.get(name) is objects[name])
    if 'Floor' not in roots:
        issue(['Floor'], 'missing_floor')
    for name in sorted(structural - roots):
        issue([name], 'missing_geometry')

    planes = {name: _plane_normal(usable[name]) for name in roots
              if not usable[name].material_closed}
    contacts = {}
    ambiguities = {}
    attachments = {}
    attachment_issues = {}
    proximity = {name: _proximity_samples(mesh) for name, mesh in usable.items()}

    for name in asset_names:
        mesh = usable.get(name)
        evidence[name] = {
            'status': 'unresolved', 'reason': None,
            'centroid_method': 'surface_area_approximation',
            'supports': [], 'rooted_supports': [], 'contacts': {},
            'contact_count': 0, 'rooted_contact_count': 0,
            'attachment_target': None, 'attachment_source': None,
            'attachment_contact': None, 'root_path': [], 'rooted': False,
        }
        if mesh is None:
            issue([name], 'missing_geometry')
            evidence[name]['reason'] = 'missing_geometry'
            continue
        bottom = _sample_bottom_points(op, mesh)
        contacts[name] = {}
        ambiguities[name] = set()
        if not bottom:
            ambiguities[name].add('missing_bottom_samples')
        lower, upper = mesh.bounds
        centroid = op._surface_centroid_xy(
            mesh.verts, mesh.tris,
            ((lower.x + upper.x) / 2, (lower.y + upper.y) / 2))
        evidence[name]['centroid_xy'] = [float(v) for v in centroid]
        evidence[name]['sample_count'] = len(bottom)
        side_samples, complete = proximity[name]
        evidence[name]['proximity_sampling'] = {
            'sample_count': len(side_samples), 'vertex_count': len(mesh.verts),
            'complete': complete, 'limit': PROXIMITY_SAMPLE_LIMIT,
        }
        evidence[name]['proximity_incomplete_neighbors'] = []
        evidence[name]['proximity_exclusion_evidence'] = {}

        obj = objects[name]
        parent = getattr(obj, 'parent', None)
        explicit = obj.get('physics_attachment_target') if hasattr(obj, 'get') else None
        confirmed = bool(obj.get('physics_attachment_confirmed', False)) if hasattr(obj, 'get') else False
        evidence[name]['parent'] = parent.name if parent is not None else None
        evidence[name]['parent_attachment_confirmed'] = confirmed
        targets = set()
        if parent is not None and confirmed:
            targets.add(parent.name)
            evidence[name]['attachment_source'] = 'confirmed_parent'
        if isinstance(explicit, str) and explicit.strip():
            targets.add(explicit.strip())
            evidence[name]['attachment_source'] = 'physics_attachment_target'
        if len(targets) > 1:
            attachment_issues[name] = 'conflicting_attachment_targets'
        elif targets:
            target = next(iter(targets))
            evidence[name]['attachment_target'] = target
            target_mesh = usable.get(target)
            if target == name:
                attachment_issues[name] = 'attachment_cycle'
            elif target_mesh is None:
                attachment_issues[name] = 'attachment_target_missing_geometry'
            else:
                reverse_samples, reverse_complete = proximity[target]
                touches = _touches(mesh, target_mesh, list(side_samples) + bottom,
                                   reverse_samples, wall_tol, complete and reverse_complete)
                evidence[name]['attachment_contact'] = touches
                if touches is True:
                    attachments[name] = target
                else:
                    attachment_issues[name] = ('attachment_not_in_contact' if touches is False
                                               else 'attachment_contact_unresolved')

        mount_kind = obj.get('physics_mount_kind') if hasattr(obj, 'get') else None
        if not targets and isinstance(mount_kind, str) and mount_kind in MOUNT_KINDS:
            evidence[name]['wall_mount_kind'] = mount_kind
            matches = []
            if len(wall_roots) <= WALL_LIMIT:
                for target in wall_roots:
                    witness = find_flush_wall_contact(mesh, usable[target],
                                                      float(op.PENETRATION_TOL))
                    if witness is not None:
                        matches.append((target, witness))
            if len(matches) == 1:
                target, witness = matches[0]
                attachments[name] = target
                evidence[name].update(attachment_target=target,
                                      attachment_source='physics_mount_kind',
                                      attachment_contact=True, wall_mount_contact=witness)
            else:
                attachment_issues[name] = ('ambiguous_wall_mount' if matches
                                          else 'wall_mount_not_flush')

        for support, candidate in usable.items():
            if support == name or not _near_bounds(mesh, candidate, max(contact_tol, press, wall_tol)):
                continue
            points = []
            plane = planes.get(support)
            # Cast only from the target's actual lower surface.  The support
            # face must push upwards: an upper object's underside never counts.
            for point in bottom:
                origin = point + Vector((0.0, 0.0, press + epsilon))
                hit = candidate.bvh.ray_cast(origin, down)
                if hit and hit[0] is not None:
                    location, _, index, _ = hit
                    gap = point.z - location.z
                    if -press - epsilon <= gap <= contact_tol:
                        # Use the real target side, not the lifted ray origin:
                        # the 6mm ray offset can cross an overhead thin sheet.
                        actual_side = point + Vector((0.0, 0.0, 1e-7))
                        nz = _reaction(candidate, index, location, actual_side, plane,
                            press if support == 'Floor' and support in roots else None,
                            mesh.bounds[1].z)
                        if nz is None:
                            ambiguities[name].add('ambiguous_support_normal')
                        elif gravity_contact(nz, gap, press, contact_tol):
                            points.append((float(location.x), float(location.y)))
                near = candidate.bvh.find_nearest(point)
                if near and near[0] is not None and near[3] <= contact_tol:
                    location, _, index, _ = near
                    gap = point.z - location.z
                    if -press - epsilon <= gap <= contact_tol:
                        # Offset is the same as the downward ray origin, so
                        # an open structural floor can resolve exact contact.
                        actual_side = point + Vector((0.0, 0.0, 1e-7))
                        nz = _reaction(candidate, index, location, actual_side, plane,
                            press if support == 'Floor' and support in roots else None,
                            mesh.bounds[1].z)
                        if nz is None:
                            ambiguities[name].add('ambiguous_support_normal')
                        elif gravity_contact(nz, gap, press, contact_tol,
                                             lateral_sq=(location.x-point.x)**2 +
                                                        (location.y-point.y)**2):
                            points.append((float(location.x), float(location.y)))
            if points:
                contacts[name][support] = sorted(set(points))

        evidence[name]['supports'] = sorted(contacts[name])
        evidence[name]['contacts'] = {
            support: [list(p) for p in points]
            for support, points in sorted(contacts[name].items())}
        evidence[name]['contact_count'] = sum(map(len, contacts[name].values()))

    stable = set(roots)
    root_paths = {name: [name] for name in roots}
    # A synchronous pass prevents object iteration order from changing results.
    while True:
        additions = {}
        for name, edges in contacts.items():
            if name in stable:
                continue
            support_names = sorted(set(edges).intersection(stable))
            points = [p for support in support_names for p in edges[support]]
            if points and op._support_area_ok(points, evidence[name]['centroid_xy'], margin):
                additions[name] = ('supported', support_names)
            elif attachments.get(name) in stable:
                additions[name] = ('attached', [attachments[name]])
        if not additions:
            break
        for name, (status, support_names) in additions.items():
            evidence[name]['status'] = status
            evidence[name]['reason'] = 'rooted_support' if status == 'supported' else 'explicit_attachment'
            if status == 'attached' and evidence[name]['attachment_source'] == 'physics_mount_kind':
                evidence[name]['reason'] = 'flush_wall_mount'
            root_paths[name] = [name] + root_paths[support_names[0]]
        stable.update(additions)

    # Complete gravity and verified attachment closure before spending work on
    # side/top diagnostics. These ambiguities never contribute support edges;
    # collision evidence is computed independently by the caller.
    for name in contacts:
        if name in stable:
            evidence[name]['proximity_diagnostics'] = 'skipped_rooted_support'
            continue
        evidence[name]['proximity_diagnostics'] = 'scanned_unrooted'
        mesh = usable[name]
        side_samples, complete = proximity[name]
        for support, candidate in usable.items():
            if support == name or not _near_bounds(mesh, candidate, max(contact_tol, press, wall_tol)):
                continue
            plane = planes.get(support)
            tolerance = wall_tol if support in structural else contact_tol
            exclusion = _proximity_exclusion(mesh, candidate, tolerance, contact_tol,
                                             support in structural)
            if exclusion is not None:
                evidence[name]['proximity_exclusion_evidence'][support] = exclusion
                continue

            # Side/top proximity is diagnostic only, never support evidence.
            # A missed small feature in a bounded search remains unresolved
            # whenever the object lacks independently sufficient rooted support.
            if not complete:
                ambiguities[name].add('proximity_sampling_incomplete')
                evidence[name]['proximity_incomplete_neighbors'].append(support)
            for point in side_samples:
                near = candidate.bvh.find_nearest(point)
                tolerance = wall_tol if support in structural else contact_tol
                if not near or near[0] is None or near[3] > tolerance:
                    continue
                normal = candidate.normal_at(near[2])
                if normal is None:
                    nz = _reaction(candidate, near[2], near[0],
                                   point + Vector((0.0, 0.0, 1e-7)), plane)
                else:
                    nz = normal.normalized().z if normal.length > 1e-12 else None
                if nz is None:
                    ambiguities[name].add('ambiguous_support_normal')
                elif abs(nz) < MIN_GRAVITY_NORMAL_Z - GRAVITY_EPS:
                    ambiguities[name].add('attachment_ambiguity' if support in structural else 'side_contact')
                elif nz <= -MIN_GRAVITY_NORMAL_Z + GRAVITY_EPS and support in structural:
                    ambiguities[name].add('attachment_ambiguity')

    for name, edges in contacts.items():
        ev = evidence[name]
        ev['rooted_supports'] = sorted(set(edges).intersection(stable))
        points = [p for support in ev['rooted_supports'] for p in edges[support]]
        ev['rooted_contact_count'] = len(points)
        ev['ambiguities'] = sorted(ambiguities[name])
        ev['root_path'] = root_paths.get(name, [])
        ev['rooted'] = name in stable
        if name in stable:
            continue
        if name in attachment_issues:
            reason = attachment_issues[name]
            issue([name], reason)
            ev.update(status='unresolved', reason=reason)
        elif name in attachments:
            reason = 'unrooted_attachment'
            issue([name, attachments[name]], reason)
            ev.update(status='unresolved', reason=reason)
        elif edges and not points:
            unstable.append(name)
            ev.update(status='unstable_support', reason='unrooted_support')
        elif ambiguities[name]:
            for reason in sorted(ambiguities[name]):
                issue([name], reason)
            if not edges and not ({'ambiguous_support_normal', 'proximity_sampling_incomplete',
                                   'attachment_ambiguity', 'missing_bottom_samples'} & ambiguities[name]):
                # Side contact or upper-corner proximity cannot erase the
                # observed absence of downward support in the legacy result.
                floating.append(name)
                ev.update(status='floating', reason='no_upward_support')
            else:
                ev.update(status='unresolved', reason=sorted(ambiguities[name])[0])
        elif points:
            unstable.append(name)
            ev.update(status='unstable_support', reason='centroid_outside_support_hull')
        else:
            floating.append(name)
            ev.update(status='floating', reason='no_upward_support')

    return {'floating': sorted(floating), 'unstable_support': sorted(unstable),
            'unresolved': unresolved, 'evidence': evidence}
