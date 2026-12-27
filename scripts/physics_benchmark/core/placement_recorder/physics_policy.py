"""Explain checker decisions without changing geometric tolerances or gates.

Repair candidates identify a problem to solve; they never authorize an arbitrary
translation. Evidence tasks must be resolved before whole-scene acceptance.
"""

POLICY_VERSION = '2026-12-24.1'


def _clear_evidence_is_complete(report):
    assets, roots = report.get('checked_assets'), report.get('checked_structures')
    meshes, supports = report.get('mesh_evidence'), report.get('support_evidence')
    boundary = report.get('boundary_evidence')
    completed = report.get('completed_checks')
    pairs = report.get('pair_evidence')
    if (not isinstance(assets, list) or not isinstance(roots, list)
            or not isinstance(meshes, dict) or not isinstance(supports, dict)
            or not isinstance(boundary, list) or not roots
            or not isinstance(completed, list)
            or not {'mesh', 'collision', 'support', 'boundary'} <= set(completed)
            or not isinstance(pairs, list)):
        return False
    if not all(isinstance(n, str) for n in assets + roots):
        return False
    if not set(assets + roots) <= set(meshes) or set(supports) != set(assets):
        return False
    for name in assets + roots:
        ev = meshes[name]
        if (not isinstance(ev, dict) or not isinstance(ev.get('material_closed'), bool)
                or any(type(ev.get(k)) is not int or ev[k] < 0 for k in
                       ('components', 'closed_components', 'boundary_edges', 'nonmanifold_edges'))
                or ev['components'] < 1):
            return False
    if any(not isinstance(ev, dict) or ev.get('status') != 'no_penetration_observed'
           for ev in pairs):
        return False
    for name in assets:
        ev = supports[name]
        if not isinstance(ev, dict):
            return False
        path = ev.get('root_path')
        if (ev.get('status') not in ('supported', 'attached') or ev.get('rooted') is not True
                or not isinstance(path, list) or len(path) < 2
                or path[0] != name or path[-1] not in roots
                or not all(isinstance(n, str) and n in meshes for n in path)):
            return False
        if len(set(path)) != len(path):
            return False
        for child, parent in zip(path, path[1:]):
            child_ev = supports.get(child, {})
            if not isinstance(child_ev, dict):
                return False
            if child_ev.get('status') == 'supported':
                if parent not in child_ev.get('rooted_supports', []):
                    return False
            elif child_ev.get('status') == 'attached':
                if (child_ev.get('attachment_target') != parent
                        or child_ev.get('attachment_contact') is not True):
                    return False
            else:
                return False
    inside = set()
    for ev in boundary:
        if not isinstance(ev, dict) or ev.get('status') != 'inside_margin':
            return False
        names = ev.get('names')
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            return False
        inside.update(names)
    return set(assets) <= inside


def classify_report(report, *, floor_is_placement_plane=False):
    """Route a complete checker report; acceptance requires its existing gate.

    A declared placement plane is the flat floor reconstructed from the source
    layout. Arbitrary source floors require reference verification first.
    """
    tasks, repairs = [], []
    required = ('penetration_pairs', 'floating', 'unstable_support',
                'below_floor', 'out_of_bounds', 'unresolved')
    if any(not isinstance(report.get(k), list) for k in required):
        return {'policy_version': POLICY_VERSION, 'status': 'needs_evidence',
                'accepted': False, 'repair_candidates': [],
                'evidence_tasks': [{'names': [], 'kind': 'incomplete_report',
                                    'reason': 'missing_or_invalid_issue_collections'}]}
    for names in report['penetration_pairs']:
        repairs.append({'names': list(names), 'kind': 'penetration'})
    for name in report['floating']:
        repairs.append({'names': [name], 'kind': 'missing_upward_support'})
    for item in report['out_of_bounds']:
        if isinstance(item, dict):
            name, depth = item['name'], item.get('depth_m')
        else:
            name, depth = item
        repairs.append({'names': [name], 'kind': 'out_of_bounds', 'depth_m': depth})
    floor_names = set()
    for item in report['below_floor']:
        name = item['name']
        floor_names.add(name)
        (repairs if floor_is_placement_plane else tasks).append({
            'names': [name], 'kind': 'below_floor' if floor_is_placement_plane else 'reference_floor',
            'depth_m': item.get('depth_m')})
    for name in report.get('unstable_support', []):
        evidence = report.get('support_evidence', {}).get(name, {})
        kind = ('support_graph' if evidence.get('reason') == 'unrooted_support'
                else 'stability_model')
        tasks.append({'names': [name], 'kind': kind,
                      'reason': evidence.get('reason', 'support_not_verified')})
    for item in report['unresolved']:
        reason = item.get('reason', 'unspecified')
        names = item.get('names', [])
        if reason == 'below_reference_floor' and names and set(names) <= floor_names:
            continue  # Same observation is already routed above; never re-count.
        if reason == 'soft_contact_review':
            kind = 'soft_contact'
        elif reason == 'internal_vertical_gap':
            kind = 'asset_integrity'
        elif reason == 'proximity_sampling_incomplete':
            kind = 'contact_geometry'
        elif reason in ('persistent_mesh_crossing', 'unresolved_cm_review',
                        'open_mesh_contact_or_crossing', 'open_material_interior_unverified',
                        'indeterminate_material_query'):
            kind = 'material_geometry'
        elif ('attachment' in reason or reason in ('side_contact', 'wall_mount_not_flush',
                                                   'ambiguous_wall_mount')):
            kind = 'attachment_relation'
        elif reason.startswith('boundary_'):
            kind = 'boundary_geometry'
        elif reason == 'below_reference_floor':
            kind = 'reference_floor'
        else:
            kind = 'unclassified_evidence'
        tasks.append({'names': list(names), 'kind': kind, 'reason': reason})
    if not tasks and not repairs and report.get('eligible_for_automatic_acceptance') is not True:
        tasks.append({'names': [], 'kind': 'upstream_gate', 'reason': 'checker_did_not_accept'})
    if not tasks and not repairs and not _clear_evidence_is_complete(report):
        tasks.append({'names': [], 'kind': 'incomplete_report',
                      'reason': 'missing_or_inconsistent_geometry_support_boundary_evidence'})
    status = ('needs_repair_and_evidence' if tasks and repairs else
              'needs_evidence' if tasks else 'needs_repair' if repairs else 'pass')
    return {'policy_version': POLICY_VERSION,
            'status': status,
            'accepted': status == 'pass', 'repair_candidates': repairs,
            'evidence_tasks': tasks}


def numeric_contract(op):
    """Read actual configured values; do not duplicate tunable thresholds."""
    return {'policy_version': POLICY_VERSION, 'units': 'meters',
            'material_penetration_witness_tolerance': float(op.PENETRATION_TOL),
            'reference_floor_penetration_tolerance': float(op.FLOOR_PENETRATION_TOL),
            'gravity_contact_search_tolerance': float(op.FLOATING_TOL),
            'approximate_centroid_support_margin': float(op.SUPPORT_MARGIN),
            'explicit_attachment_search_tolerance': float(op.WALL_CONTACT_TOL),
            'wall_mount_flush_tolerance': float(op.PENETRATION_TOL),
            'boundary_projection_margin': float(op.BOUNDARY_MARGIN),
            'support_center_model': 'surface_area_approximation',
            'proximity_is_attachment_proof': False,
            'open_topology_is_placement_defect': False,
            'budget_exhaustion_is_placement_defect': False}
