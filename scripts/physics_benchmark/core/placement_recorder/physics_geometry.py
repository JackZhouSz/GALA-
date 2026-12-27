"""Read-only triangle geometry for the candidate physics checker.

Bounding boxes only reject separated pairs. Material witnesses require closed,
orientable triangle boundaries. Open or ambiguous containment is not certified.
No vertex-normal inset is used to create or reject an intersection.
"""
from collections import defaultdict, deque
import math

from mathutils import Vector
from mathutils.bvhtree import BVHTree


RAY_DIRECTIONS = tuple(Vector(v).normalized() for v in (
    (1.0, .3713907, .5291731), (.217391, 1.0, .6180339), (.4142135, .2718281, 1.0)))


class MeshGeometry:
    def __init__(self, name, verts, tris):
        self.name = name
        self.verts = [Vector(v) for v in verts]
        self.tris = [tuple(t) for t in tris if
                     (self.verts[t[1]] - self.verts[t[0]]).cross(
                         self.verts[t[2]] - self.verts[t[0]]).length > 1e-12]
        if not self.tris:
            raise ValueError('No nondegenerate triangles: ' + name)
        self.bounds = tuple(Vector([fn(v[k] for v in self.verts) for k in range(3)])
                            for fn in (min, max))
        self.bvh = BVHTree.FromPolygons(self.verts, self.tris, all_triangles=True)
        self._orient = [1] * len(self.tris)
        self._normals = {}
        self._closed_faces = set()
        self.components = []
        self.face_component = {}
        self._component_parents = None
        self._material_groups_cache = None
        self.material_closed, self.topology = self._classify_topology()

    def _classify_topology(self):
        # Keep independently closed panels separate, even when their vertices
        # happen to touch. Global welding would turn a valid cabinet into a
        # nonmanifold mesh at panel seams.
        raw_edges = defaultdict(int)
        for tri in self.tris:
            for a, b in zip(tri, tri[1:] + tri[:1]):
                raw_edges[tuple(sorted((a, b)))] += 1
        already_closed = all(n == 2 for n in raw_edges.values())
        # Weld only analytical topology when imported seam indices are split;
        # preserve actual world positions and never fill holes.
        ids, welded = {}, []
        for i, v in enumerate(self.verts):
            key = tuple(round(float(c), 7) for c in v)
            if key not in ids:
                ids[key] = len(ids)
            welded.append(i if already_closed else ids[key])
        edges = defaultdict(list)
        for ti, tri in enumerate(self.tris):
            vertices = [welded[i] for i in tri]
            for a, b in zip(vertices, vertices[1:] + vertices[:1]):
                if a == b:
                    continue
                edges[tuple(sorted((a, b)))].append((ti, 1 if a < b else -1))
        adjacency = defaultdict(list)
        invalid_faces = set()
        for members in edges.values():
            if len(members) != 2:
                invalid_faces.update(t for t, direction in members)
                continue
            (a, da), (b, db) = members
            adjacency[a].append((b, -da * db))
            adjacency[b].append((a, -da * db))
        seen = set()
        components = 0
        closed_components = 0
        origin = (self.bounds[0] + self.bounds[1]) / 2
        for start in range(len(self.tris)):
            if start in seen:
                continue
            components += 1
            queue, component, orientations = deque([start]), [], {start: 1}
            consistent = True
            seen.add(start)
            while queue:
                t = queue.popleft()
                component.append(t)
                for n, relation in adjacency[t]:
                    desired = orientations[t] * relation
                    if n in orientations and orientations[n] != desired:
                        consistent = False
                    if n not in seen:
                        seen.add(n)
                        orientations[n] = desired
                        queue.append(n)
            volume = 0.0
            for t in component:
                a, b, c = (self.verts[i] - origin for i in self.tris[t])
                volume += orientations[t] * a.dot(b.cross(c)) / 6
            closed = consistent and not (set(component) & invalid_faces) and abs(volume) > 1e-12
            if closed:
                closed_components += 1
                self._closed_faces.update(component)
            ci = len(self.components)
            used = sorted({i for ti in component for i in self.tris[ti]})
            compact_ids = {original: local for local, original in enumerate(used)}
            compact_vertices = [self.verts[i] for i in used]
            compact_faces = [tuple(compact_ids[i] for i in self.tris[t]) for t in component]
            component_bounds = tuple(Vector([fn(self.verts[i][k] for i in used) for k in range(3)])
                                     for fn in (min, max))
            self.components.append({'faces': component, 'vertices': used, 'closed': closed,
                                    'bounds': component_bounds,
                                    'bvh': BVHTree.FromPolygons(compact_vertices, compact_faces, all_triangles=True)})
            self.face_component.update({ti: ci for ti in component})
            for t in component:
                self._orient[t] = orientations[t] * (-1 if volume < 0 else 1)
        closed = len(self._closed_faces) == len(self.tris)
        return closed, {'components': components, 'closed_components': closed_components,
                        'boundary_edges': sum(len(m) == 1 for m in edges.values()),
                        'nonmanifold_edges': sum(len(m) > 2 for m in edges.values())}

    def _ray_parity(self, point, direction, bvh=None):
        origin = Vector(point)
        max_distance = (self.bounds[1] - self.bounds[0]).length * 3 + 1
        traveled = 0.0
        hits = 0
        for _ in range(256):
            loc, _normal, _index, distance = (bvh or self.bvh).ray_cast(origin, direction, max_distance - traveled)
            if loc is None:
                return bool(hits % 2)
            step = max(1e-6, abs(float(distance)) * 1e-7)
            origin = loc + direction * step
            traveled += distance + step
            hits += 1
            if traveled >= max_distance:
                return bool(hits % 2)
        return None

    def _component_contains(self, index, point):
        component = self.components[index]
        if not component['closed']:
            return None
        if any(point[k] < component['bounds'][0][k] or point[k] > component['bounds'][1][k] for k in range(3)):
            return False
        states = [self._ray_parity(point, d, component['bvh']) for d in RAY_DIRECTIONS]
        return states[0] if states[0] is not None and all(s == states[0] for s in states) else None

    def _nesting(self):
        if self._component_parents is not None:
            return self._component_parents
        parents = {}
        for i, component in enumerate(self.components):
            if not component['closed']:
                continue
            candidates = []
            for j, other in enumerate(self.components):
                if i == j or not other['closed']:
                    continue
                # Bounds only rule nesting out. Actual boundaries must be
                # disjoint, and sampled child geometry must be inside parent.
                if not all(component['bounds'][0][k] > other['bounds'][0][k] + 1e-7 and
                           component['bounds'][1][k] < other['bounds'][1][k] - 1e-7 for k in range(3)):
                    continue
                if component['bvh'].overlap(other['bvh']):
                    continue
                vertices = component['vertices']
                checks = vertices[::max(1, math.ceil(len(vertices) / 64))]
                if checks and all(self._component_contains(j, self.verts[v]) is True for v in checks):
                    span = other['bounds'][1] - other['bounds'][0]
                    candidates.append((span.x * span.y * span.z, j))
            if candidates:
                parents[i] = min(candidates)[1]
        self._component_parents = parents
        return parents

    def contains(self, point, clearance=0.0):
        """True/False/None: even-odd material interior, preserving nested voids.

        Topological closure is necessary, not a guarantee against self-intersection.
        Conflicting rays and nonclosed meshes remain unresolved.
        """
        p = Vector(point)
        if any(p[k] < self.bounds[0][k] or p[k] > self.bounds[1][k] for k in range(3)):
            return False
        if not self.material_closed:
            return None
        near = self.bvh.find_nearest(p)
        if near[0] is None:
            return None
        if near[3] <= clearance + 1e-7:
            return False
        states = [self._component_contains(i, p) for i in range(len(self.components))]
        if any(state is None for state in states):
            return None
        parents = self._nesting()
        groups = defaultdict(int)
        for i, inside in enumerate(states):
            if not inside:
                continue
            root = i
            while root in parents:
                root = parents[root]
            groups[root] += 1
        # Independent intersecting solids are a union, not XOR. Only nested,
        # nonintersecting material boundaries in the same root alternate voids.
        return any(count % 2 for count in groups.values())

    def normal_at(self, index):
        if index in self._normals:
            return self._normals[index]
        if index not in self._closed_faces:
            return None
        a, b, c = [self.verts[i] for i in self.tris[index]]
        normal = (b - a).cross(c - a).normalized() * self._orient[index]
        # An inner closed boundary can enclose a cavity, not another solid.
        # Nesting is defined among closed components. An unrelated open
        # decoration must not reverse the reaction on a closed cavity floor.
        component = self.face_component[index]
        parents, depth = self._nesting(), 0
        while component in parents:
            component = parents[component]
            depth += 1
        if depth % 2:
            normal = -normal
        self._normals[index] = normal
        return normal

    def surface_normal_at(self, index):
        """Unsigned geometric face direction for two-sided surface contacts.

        This does not assign material interior to an open surface. A caller may
        orient it toward a witnessed ray origin, never toward an arbitrary AABB.
        """
        a, b, c = [self.verts[i] for i in self.tris[index]]
        return (b - a).cross(c - a).normalized()

    def surface_samples(self, triangle_ids=None, limit=384):
        # Surface-overlap candidates alone omit fully buried disconnected parts.
        # Sample every component, preserving at least one face in each.
        selected = set(triangle_ids or [])
        per_component = max(1, limit // max(1, len(self.components)))
        for component in self.components:
            faces = component['faces']
            selected.update(faces[::max(1, math.ceil(len(faces) / per_component))])
        for index in sorted(selected):
            a, b, c = [self.verts[i] for i in self.tris[index]]
            yield (a + b + c) / 3, index
            yield a, index

    def material_groups(self):
        """Keep all closed boundaries together; isolate unrelated open surfaces.

        A drawer/shelf with open geometry must not erase the reliable closed
        cabinet body. Keeping closed components in one group preserves nested
        voids and intersecting solid unions in the existing material predicate.
        """
        if self.material_closed or len(self.components) < 2:
            return [self]
        if self._material_groups_cache is not None:
            return self._material_groups_cache
        closed_faces = [face for c in self.components if c['closed'] for face in c['faces']]
        if not closed_faces:
            return [self]
        face_groups = [('closed_material', closed_faces)]
        face_groups.extend(('open_component_%d' % i, c['faces'])
                           for i, c in enumerate(self.components) if not c['closed'])
        groups = []
        for label, faces in face_groups:
            vertices = sorted({v for f in faces for v in self.tris[f]})
            remap = {v: i for i, v in enumerate(vertices)}
            part = MeshGeometry(self.name + '::' + label,
                                [self.verts[v] for v in vertices],
                                [tuple(remap[v] for v in self.tris[f]) for f in faces])
            groups.append(part)
        self._material_groups_cache = groups
        return groups


def aabb_overlap(a, b, margin=0.0):
    return all(a.bounds[0][k] <= b.bounds[1][k] + margin and
               a.bounds[1][k] >= b.bounds[0][k] - margin for k in range(3))


def separating_projection(a, b, tolerance):
    """One witnessed separating plane suffices, even for open/concave meshes.

    Project ALL actual vertices on each tested axis. Failure to find an axis
    proves nothing; it never becomes a positive collision or material claim.
    Signed interval gaps avoid treating a sheet inside a solid as separation.
    """
    import numpy as np
    axes = [Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))]
    seen = {tuple(v) for v in axes}
    for mesh in (a, b):
        step = max(1, math.ceil(len(mesh.tris) / 96))
        for ti in range(0, len(mesh.tris), step):
            v = [mesh.verts[i] for i in mesh.tris[ti]]
            for axis in ((v[1] - v[0]).cross(v[2] - v[0]), v[1]-v[0], v[2]-v[1]):
                if axis.length < 1e-10:
                    continue
                axis = axis.normalized()
                if next((x for x in axis if abs(x) > 1e-8), 1) < 0:
                    axis = -axis
                key = tuple(round(float(x), 5) for x in axis)
                if key not in seen:
                    seen.add(key)
                    axes.append(axis)
                if len(axes) >= 96:
                    break
            if len(axes) >= 96:
                break
        if len(axes) >= 96:
            break
    arrays = [np.asarray([tuple(v) for v in mesh.verts], dtype=np.float64)
              for mesh in (a, b)]
    for axis in axes:
        n = np.asarray(tuple(axis), dtype=np.float64)
        pa, pb = arrays[0] @ n, arrays[1] @ n
        amin, amax, bmin, bmax = float(pa.min()), float(pa.max()), float(pb.min()), float(pb.max())
        gap = max(bmin - amax, amin - bmax)
        if gap >= -tolerance - 2e-7:
            return {'axis': list(axis), 'signed_gap_m': gap,
                    'a_projection_m': [amin, amax], 'b_projection_m': [bmin, bmax],
                    'all_mesh_vertices_projected': True}
    return None


def component_separation(a, b, tolerance):
    """Resolve only if EVERY actual component pair has a separating plane.

    This is a negative witness, not a solid-AABB collision test. Connected open
    containers that enclose the other object remain unresolved. Work is bounded;
    skipping expensive pairs cannot become a positive or a clear result.
    """
    from types import SimpleNamespace
    cache = {}

    def view(mesh, index):
        key = (id(mesh), index)
        if key not in cache:
            c = mesh.components[index]
            ids = {v: i for i, v in enumerate(c['vertices'])}
            cache[key] = SimpleNamespace(
                bounds=c['bounds'], verts=[mesh.verts[v] for v in c['vertices']],
                tris=[tuple(ids[v] for v in mesh.tris[t]) for t in c['faces']])
        return cache[key]

    relevant = 0
    for i, ca in enumerate(a.components):
        for j, cb in enumerate(b.components):
            if any(ca['bounds'][1][k] < cb['bounds'][0][k] - 1e-7 or
                   cb['bounds'][1][k] < ca['bounds'][0][k] - 1e-7 for k in range(3)):
                continue
            relevant += 1
            if relevant > 2048:
                return None
            proof = separating_projection(view(a, i), view(b, j), tolerance)
            if proof is None:
                return None
    return {'component_pairs': len(a.components) * len(b.components),
            'projected_component_pairs': relevant,
            'all_components_checked': True}


def _coplanar_region(mesh, start):
    """Continuous planar patch; folds/nonmanifold edges stay boundaries.

    Exact coincident seam positions may connect imported triangles. No holes
    are filled, and every accepted face is checked against the seed plane.
    Cached lazily because most pairs already have cheaper material evidence.
    """
    if not hasattr(mesh, '_surface_regions'):
        mesh._surface_regions = {}
        edges = defaultdict(list)
        mesh._surface_edges = []
        for ti, tri in enumerate(mesh.tris):
            keys = [tuple(mesh.verts[v]) for v in tri]
            face_edges = [tuple(sorted((x, y))) for x, y in
                          zip(keys, keys[1:] + keys[:1])]
            mesh._surface_edges.append(face_edges)
            for edge in face_edges:
                edges[edge].append(ti)
        mesh._surface_edge_faces = edges
    if start in mesh._surface_regions:
        return mesh._surface_regions[start]
    v = [mesh.verts[i] for i in mesh.tris[start]]
    normal = (v[1] - v[0]).cross(v[2] - v[0]).normalized()
    def interior_seam(edge, neighbors):
        if len(neighbors) != 2:
            return False
        x, y = (Vector(p) for p in edge)
        sides = []
        for face in neighbors:
            opposite = [mesh.verts[i] for i in mesh.tris[face]
                        if tuple(mesh.verts[i]) not in edge]
            if len(opposite) != 1:
                return False
            sides.append((y - x).cross(opposite[0] - x).dot(normal))
        # Only opposite-side incidence makes a shared planar edge interior.
        # Same-side overlapping triangles leave it a real/ambiguous boundary.
        return ((sides[0] < 0 < sides[1]) or
                (sides[1] < 0 < sides[0]))

    faces, queue = {start}, [start]
    while queue:
        face = queue.pop()
        for edge in mesh._surface_edges[face]:
            neighbors = mesh._surface_edge_faces[edge]
            if not interior_seam(edge, neighbors):
                continue
            for other in neighbors:
                if other in faces:
                    continue
                vertices = [mesh.verts[i] for i in mesh.tris[other]]
                n = (vertices[1] - vertices[0]).cross(vertices[2] - vertices[0]).normalized()
                if (normal.cross(n).length > 1e-6 or
                        any(abs((p - v[0]).dot(normal)) > 1e-7 for p in vertices)):
                    continue
                faces.add(other)
                queue.append(other)
    boundary = set()
    for face in faces:
        for edge in mesh._surface_edges[face]:
            neighbors = mesh._surface_edge_faces[edge]
            if not interior_seam(edge, neighbors) or not all(t in faces for t in neighbors):
                boundary.add(edge)
    region = {'faces': sorted(faces), 'normal': normal, 'origin': v[0],
              'boundary': [(Vector(x), Vector(y)) for x, y in sorted(boundary)]}
    for face in faces:
        mesh._surface_regions[face] = region
    return region


def _plane_intervals(mesh, region, origin, normal, line_origin, direction):
    """Actual triangle/plane segments projected onto their intersection line."""
    intervals = []
    for ti in region['faces']:
        vertices = [mesh.verts[i] for i in mesh.tris[ti]]
        distances = [(p - origin).dot(normal) for p in vertices]
        points = [p for p, d in zip(vertices, distances) if abs(d) <= 1e-7]
        for i, j in ((0, 1), (1, 2), (2, 0)):
            if distances[i] * distances[j] < 0:
                fraction = distances[i] / (distances[i] - distances[j])
                points.append(vertices[i].lerp(vertices[j], fraction))
        if len(points) >= 2:
            values = [(p - line_origin).dot(direction) for p in points]
            intervals.append((min(values), max(values)))
    merged = []
    for lo, hi in sorted(intervals):
        if merged and lo <= merged[-1][1] + 1e-7:
            merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
        else:
            merged.append((lo, hi))
    return merged


def _region_clearance(region, point):
    if not region['boundary']:
        return 0.0  # A patch with no witnessed boundary is not certified.
    distances = []
    for x, y in region['boundary']:
        edge = y - x
        fraction = max(0.0, min(1.0, (point - x).dot(edge) / edge.length_squared))
        distances.append((point - (x + edge * fraction)).length)
    return min(distances)


def _transverse_crossing(a, ta, b, tb, tolerance):
    """A shared interior segment of two planar patches is a crossing witness.

    Triangle edges internal to a coplanar patch do not limit penetration depth.
    Actual patch boundaries do: edge/T/fold contact cannot become crossing.
    Failure to find a witness is not a global collision-clear certificate.
    """
    ra, rb = _coplanar_region(a, ta), _coplanar_region(b, tb)
    na, nb = ra['normal'], rb['normal']
    cross = na.cross(nb)
    sine = cross.length
    if sine < .001415:
        return None
    direction = cross / sine
    # Solve the two plane equations without depending on triangle order.
    ca, cb = na.dot(ra['origin']), nb.dot(rb['origin'])
    line_origin = (nb.cross(cross) * ca + cross.cross(na) * cb) / (sine * sine)
    ia = _plane_intervals(a, ra, rb['origin'], nb, line_origin, direction)
    ib = _plane_intervals(b, rb, ra['origin'], na, line_origin, direction)
    for alo, ahi in ia:
        for blo, bhi in ib:
            lo, hi = max(alo, blo), min(ahi, bhi)
            if hi - lo <= 2 * tolerance:
                continue
            point = line_origin + direction * ((lo + hi) / 2)
            clearance_a, clearance_b = _region_clearance(ra, point), _region_clearance(rb, point)
            # A disk wholly inside each patch witnesses surface on BOTH sides
            # of the other plane beyond the unchanged penetration tolerance.
            if min(clearance_a, clearance_b) * sine > tolerance + 2e-7:
                return {'point': list(point), 'intersection_segment_m':
                        [list(line_origin + direction * lo), list(line_origin + direction * hi)],
                        'patch_boundary_clearance_m': [clearance_a, clearance_b],
                        'plane_angle_sine': sine,
                        'coplanar_patch_triangles': [len(ra['faces']), len(rb['faces'])]}
    return None


def collision_evidence(a, b, tolerance=.002, *, refine_material_groups=True):
    """Observed geometry outcome, not a global exact collision certificate."""
    if not aabb_overlap(a, b):
        return {'status': 'separated', 'method': 'broad_phase_disjoint'}
    separation = separating_projection(a, b, tolerance)
    if separation is not None:
        return {'status': 'no_penetration_observed', 'method': 'actual_vertex_separating_projection',
                'separation': separation}
    if len(a.components) > 1 or len(b.components) > 1:
        components = component_separation(a, b, tolerance)
        if components is not None:
            return {'status': 'no_penetration_observed', 'method': 'actual_component_separating_projections',
                    'separation': components}
    overlaps = a.bvh.overlap(b.bvh)
    selected_a = sorted({i for i, j in overlaps})
    selected_b = sorted({j for i, j in overlaps})
    indeterminate = False
    # Evaluate exact mesh surfaces and interiors, never inset mesh overlap.
    for source, target, ids in ((a, b, selected_a), (b, a, selected_b)):
        if not target.material_closed:
            continue
        for point, index in source.surface_samples(ids):
            state = target.contains(point, clearance=tolerance)
            indeterminate = indeterminate or state is None
            if state is True:
                return {'status': 'penetration', 'method': 'material_interior_witness',
                        'source': source.name, 'target': target.name,
                        'point': list(point), 'clearance_m': target.bvh.find_nearest(point)[3]}
    checked_regions = set()
    for ia, ib in overlaps:
        # A region pair has the same intersection regardless of which BVH
        # triangle pair led here. Avoid repeating full-patch segment queries.
        ra, rb = _coplanar_region(a, ia), _coplanar_region(b, ib)
        key = (id(ra), id(rb))
        if key in checked_regions:
            continue
        checked_regions.add(key)
        crossing = _transverse_crossing(a, ia, b, ib, tolerance)
        if crossing is not None:
            return {'status': 'penetration', 'method': 'transverse_surface_crossing',
                    'triangle_a': ia, 'triangle_b': ib, 'surface_witness': crossing}
    if refine_material_groups and not (a.material_closed and b.material_closed):
        ga, gb = a.material_groups(), b.material_groups()
        split = len(ga) > 1 or len(gb) > 1
        # An exhausted work budget leaves the original pair unresolved.
        if split and len(ga) * len(gb) <= 256:
            evidence = []
            unknown = False
            for part_a in ga:
                for part_b in gb:
                    result = collision_evidence(part_a, part_b, tolerance,
                                                refine_material_groups=False)
                    result['groups'] = [part_a.name, part_b.name]
                    evidence.append(result)
                    if result['status'] == 'penetration':
                        return {'status': 'penetration', 'method': 'material_group_penetration',
                                'witness': result}
                    unknown = unknown or result['status'] == 'unresolved'
            if not unknown:
                return {'status': 'no_penetration_observed', 'method': 'closed_material_and_open_surface_groups',
                        'group_pairs_checked': len(evidence), 'group_evidence': evidence}
    # Coincident closed boundaries (duplicate solids) have no strictly interior
    # surface vertex. Seek a point in both material interiors instead.
    if a.material_closed and b.material_closed:
        for point, index in a.surface_samples(selected_a, limit=128):
            normal = a.normal_at(index)
            if normal is None:
                continue
            witness = point - normal * (tolerance * 1.1)
            inside_a = a.contains(witness, clearance=tolerance)
            inside_b = b.contains(witness, clearance=tolerance)
            indeterminate = indeterminate or inside_a is None or inside_b is None
            if inside_a is True and inside_b is True:
                return {'status': 'penetration', 'method': 'shared_material_witness', 'point': list(witness)}
    if indeterminate:
        return {'status': 'unresolved', 'method': 'indeterminate_material_query'}
    if overlaps and not (a.material_closed and b.material_closed):
        return {'status': 'unresolved', 'method': 'open_mesh_contact_or_crossing',
                'raw_triangle_pairs': len(overlaps)}
    if not overlaps and not (a.material_closed and b.material_closed):
        # There is no observed surface crossing. Unknown volume cannot be inferred
        # from a bounding box; report the material limitation separately.
        return {'status': 'unresolved', 'method': 'open_material_interior_unverified',
                'material_interior_verified': False}
    return {'status': 'no_penetration_observed', 'method': 'mesh_surface_and_material_samples',
            'raw_triangle_pairs': len(overlaps)}
