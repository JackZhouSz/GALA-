"""Geometry-based candidate checker with explicit uncertainty reporting."""
from .physics_geometry import MeshGeometry, aabb_overlap
from .physics_config import ConfiguredOperator, checker_info, resolve_profile, resolve_acceptance


def check_scene(op, context, assets, *, geometry_cache=None, profile=None, acceptance=None):
    from .physics_collision import collision_evidence
    from .physics_support import analyze_support
    from .physics_policy import classify_report, numeric_contract
    selected=resolve_profile(profile)
    mode=resolve_acceptance(selected, acceptance)
    op=ConfiguredOperator(op,selected)
    assets=list(assets)
    graph = context.evaluated_depsgraph_get()
    structs = [context.scene.objects.get(n) for n in op.get_struct_names()]
    structs = [o for o in structs if o is not None and o.type == 'MESH']
    if geometry_cache is not None:
        geometry_cache.retain_names(o.name for o in list(assets) + structs)
    report = {'penetration_pairs': [], 'floating': [], 'unstable_support': [],
              'out_of_bounds': [], 'below_floor': [], 'unresolved': [], 'pair_evidence': [],
              'mesh_evidence': {}, 'support_evidence': {}, 'data_quality_notes': [],
              'validation_scope': 'candidate triangle-material samples and rooted gravity support'}
    report['checked_assets'] = sorted(o.name for o in assets if o not in structs)
    report['checked_structures'] = sorted(o.name for o in structs)
    meshes, raw_cache = {}, {}
    for obj in list(assets) + structs:
        if obj.name in meshes:
            continue
        try:
            verts, tris = op._world_mesh_data(obj, graph)
            if not verts or not tris:
                raise ValueError('Missing mesh')
            mesh = (MeshGeometry(obj.name, verts, tris) if geometry_cache is None
                    else geometry_cache.get(obj.name, verts, tris))
            meshes[obj.name] = mesh
            raw_cache[obj.name] = (mesh.verts, mesh.tris)
            report['mesh_evidence'][obj.name] = {'material_closed': mesh.material_closed, **mesh.topology}
            if obj in assets and not mesh.material_closed:
                report['data_quality_notes'].append({'names': [obj.name], 'reason': 'open_surface_material_unspecified',
                    'scope': 'Topology alone is not a placement defect; uncertain overlapping pairs are reviewed individually.'})
        except (ValueError, TypeError) as error:
            report['unresolved'].append({'names': [obj.name], 'reason': 'invalid_mesh', 'detail': str(error)})
    struct_names = {o.name for o in structs}
    floor_mesh = meshes.get('Floor')
    if floor_mesh is not None:
        for obj in assets:
            mesh = meshes.get(obj.name)
            if mesh is None:
                continue
            depth = floor_mesh.bounds[1].z - mesh.bounds[0].z
            if depth > op.FLOOR_PENETRATION_TOL:
                report['below_floor'].append({'name': obj.name, 'depth_m': depth})
                report['unresolved'].append({'names': [obj.name], 'reason': 'below_reference_floor', 'depth_m': depth})
    names = list(meshes)
    for i, a_name in enumerate(names):
        for b_name in names[i+1:]:
            if a_name in struct_names and b_name in struct_names:
                continue
            a, b = meshes[a_name], meshes[b_name]
            if not aabb_overlap(a, b):
                continue
            tol = op.PENETRATION_TOL
            if 'Floor' in (a_name, b_name):
                floor = a if a_name == 'Floor' else b
                obj = b if a_name == 'Floor' else a
                if floor.bounds[1].z - obj.bounds[0].z <= op.FLOOR_PENETRATION_TOL:
                    continue
                tol = op.FLOOR_PENETRATION_TOL
            evidence = collision_evidence(a, b, tolerance=tol, profile=selected.name)
            evidence['names'] = [a_name, b_name]
            report['pair_evidence'].append(evidence)
            if evidence['status'] == 'penetration':
                report['penetration_pairs'].append((a_name, b_name))
            elif evidence['status'] == 'unresolved':
                report['unresolved'].append({'names': [a_name, b_name], 'reason': evidence['method']})
    support = analyze_support(op, context, assets, structs, meshes)
    report['floating'] = support['floating']
    report['unstable_support'] = support['unstable_support']
    report['unresolved'].extend(support.get('unresolved', []))
    report['support_evidence'] = support.get('evidence', {})
    boundary = op.check_out_of_bounds(assets, mesh_cache=raw_cache, depsgraph=graph, detailed=True)
    report['out_of_bounds'] = boundary['out_of_bounds']
    report['boundary_evidence'] = boundary['evidence']
    report['unresolved'].extend(boundary['unresolved'])
    report['eligible_for_automatic_acceptance'] = not any(report[k] for k in (
        'penetration_pairs', 'floating', 'unstable_support', 'out_of_bounds', 'below_floor', 'unresolved'))
    report['validated_for_batch_repair'] = False
    report['completed_checks'] = ['mesh', 'collision', 'support', 'boundary']
    report['numeric_contract'] = numeric_contract(op)
    report['checker_info'] = checker_info(selected.name, acceptance=mode)
    report['decision'] = classify_report(report)
    if mode == 'basic':
        from .physics_basic import assess
        return assess(op, report, assets, meshes)
    return report
