"""Conservative continuous XY material containment, without optional dependencies.

Projected triangles are clipped against a triangulation of the simple room.
Remaining polygons are certified in the room's Euclidean margin using convex
segment capsules or Lipschitz bounds. A budget exhaustion is uncertainty, never
clearance or a defect. Report depths are actual witness lower bounds, not claimed
exact global penetration maxima. No bounding proxy establishes a defect.
"""
import math

MAX_BOUNDARY_VERTICES = 128
MAX_MESH_VERTICES = 500000
MAX_MESH_TRIANGLES = 1000000
MAX_INGESTION_PER_REPORT = 3000000
MAX_CONVEX_EDGE_TESTS_PER_ASSET = 4000000
MAX_CONVEX_EDGE_TESTS_PER_REPORT = 20000000
MAX_PROXY_WORK = 4000
MAX_WORK_PER_ASSET = 50000
MAX_WORK_PER_REPORT = 500000
MAX_SUBDIVISION_DEPTH = 24
NUMERIC_GUARD = 1e-9  # arithmetic guard, not an expanded placement tolerance


class _Unknown(Exception):
    pass


def _cross(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def _distance(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    sq = dx*dx+dy*dy
    t = max(0., min(1., ((p[0]-a[0])*dx+(p[1]-a[1])*dy)/sq)) if sq else 0.
    return math.hypot(p[0]-a[0]-t*dx, p[1]-a[1]-t*dy)


def _on_segment(p, a, b):
    return (_cross(a, b, p) == 0 and min(a[0], b[0]) <= p[0] <= max(a[0], b[0])
            and min(a[1], b[1]) <= p[1] <= max(a[1], b[1]))


def _intersects(a, b, c, d):
    x, y, z, w = _cross(a,b,c), _cross(a,b,d), _cross(c,d,a), _cross(c,d,b)
    return ((x*y < 0 and z*w < 0) or _on_segment(c,a,b) or _on_segment(d,a,b)
            or _on_segment(a,c,d) or _on_segment(b,c,d))


def _room(boundary):
    try:
        pts = [tuple(float(v) for v in p) for p in boundary]
    except (TypeError, ValueError, OverflowError):
        raise _Unknown('invalid_boundary')
    if len(pts)>1 and pts[0] == pts[-1]:
        pts.pop()
    if len(pts)<3 or any(len(p)!=2 or not all(math.isfinite(v) for v in p) for p in pts):
        raise _Unknown('invalid_boundary')
    if len(pts)>MAX_BOUNDARY_VERTICES:
        raise _Unknown('boundary_work_limit')
    if len(set(pts))!=len(pts):
        raise _Unknown('invalid_boundary')
    edges = list(zip(pts, pts[1:]+pts[:1]))
    for i,(a,b) in enumerate(edges):
        for j,(c,d) in enumerate(edges):
            if j<=i or j==i+1 or (i==0 and j==len(edges)-1):
                continue
            if _intersects(a,b,c,d):
                raise _Unknown('invalid_boundary')
    area = sum(a[0]*b[1]-a[1]*b[0] for a,b in edges)
    if not math.isfinite(area) or abs(area)<=NUMERIC_GUARD:
        raise _Unknown('invalid_boundary')
    if area<0:
        pts.reverse()
    # Remove straight-through collinear points; backtracking is invalid.
    changed=True
    while changed and len(pts)>3:
        changed=False
        for i in range(len(pts)):
            a,b,c=pts[i-1],pts[i],pts[(i+1)%len(pts)]
            if _cross(a,b,c)==0:
                if not _on_segment(b,a,c):
                    raise _Unknown('invalid_boundary')
                pts.pop(i);changed=True;break
    convex=all(_cross(pts[i-1],pts[i],pts[(i+1)%len(pts)])>=0 for i in range(len(pts)))
    remaining=list(pts);triangles=[]
    while len(remaining)>3:
        for i,b in enumerate(remaining):
            a,c=remaining[i-1],remaining[(i+1)%len(remaining)]
            if _cross(a,b,c)<=0:
                continue
            if any(all(_cross(u,v,p)>=0 for u,v in ((a,b),(b,c),(c,a)))
                   for p in remaining if p not in (a,b,c)):
                continue
            triangles.append((a,b,c));remaining.pop(i);break
        else:
            raise _Unknown('boundary_triangulation_uncertain')
    if _cross(*remaining)<=0:
        raise _Unknown('invalid_boundary')
    triangles.append(tuple(remaining))
    return pts,convex,triangles


def _clip(poly, a, b, inside):
    """Closed halfplane clipping also retains segment/point projections."""
    if not poly:
        return []
    out=[]
    prev=poly[-1];dp=_cross(a,b,prev);kp=dp>=0 if inside else dp<=0
    for cur in poly:
        dc=_cross(a,b,cur);kc=dc>=0 if inside else dc<=0
        if kc!=kp:
            t=dp/(dp-dc)
            out.append((prev[0]+t*(cur[0]-prev[0]),prev[1]+t*(cur[1]-prev[1])))
        if kc:
            out.append(cur)
        prev,dp,kp=cur,dc,kc
    clean=[]
    for p in out:
        if not clean or p!=clean[-1]:clean.append(p)
    if len(clean)>1 and clean[0]==clean[-1]:clean.pop()
    return clean


def _subtract(poly, triangle, tick):
    remainder=poly;outside=[]
    for a,b in zip(triangle,triangle[1:]+triangle[:1]):
        tick()
        # A wholly-on-line piece belongs to the closed room triangle.
        if remainder and any(_cross(a,b,p)<0 for p in remainder):
            part=_clip(remainder,a,b,False)
            if part:outside.append(part)
        remainder=_clip(remainder,a,b,True)
        if not remainder:break
    return outside


class _MaterialCheck:
    def __init__(self, room, convex, room_tris, margin, report_budget, work_limit=None,
                 report_limit=None):
        self.work_limit=MAX_WORK_PER_ASSET if work_limit is None else work_limit
        self.report_limit=MAX_WORK_PER_REPORT if report_limit is None else report_limit
        self.room=room;self.convex=convex;self.room_tris=room_tris;self.margin=margin
        self.edges=list(zip(room,room[1:]+room[:1]))
        self.work=0;self.report_budget=report_budget;self.distances={};self.projections=set()
        self.outside_cache={}
        self.observed_edges=set()
        self.witness=None;self.depth=0.;self.tri_index=None

    def tick(self):
        self.work+=1;self.report_budget[0]+=1
        if self.work>self.work_limit or self.report_budget[0]>self.report_limit:
            raise _Unknown('boundary_work_limit')

    def distances_at(self,p):
        if p not in self.distances:
            self.tick()
            self.distances[p]=tuple(_distance(p,a,b) for a,b in self.edges)
        return self.distances[p]

    def outside(self,p):
        if p in self.outside_cache:return self.outside_cache[p]
        self.tick()
        inside=False
        for a,b in self.edges:
            if _on_segment(p,a,b):
                self.outside_cache[p]=0.
                return 0.
            if (a[1]>p[1])!=(b[1]>p[1]):
                x=a[0]+(p[1]-a[1])*(b[0]-a[0])/(b[1]-a[1])
                if p[0]<x:inside=not inside
        result=0. if inside else min(self.distances_at(p))
        self.outside_cache[p]=result
        return result

    def observe(self,points,index):
        for p in points:
            d=self.outside(p)
            if d>self.margin+NUMERIC_GUARD and d>self.depth:
                self.depth=d;self.witness=p;self.tri_index=index
        return self.witness is not None

    def certify_piece(self,poly,index):
        # Fan covers the entire convex clipped polygon, including filled interiors.
        if len(poly)<=2:
            pieces=[tuple(poly)]
        else:
            pieces=[(poly[0],poly[i],poly[i+1]) for i in range(1,len(poly)-1)]
        stack=[(p,0) for p in pieces]
        while stack:
            self.tick();part,level=stack.pop()
            mids=[((a[0]+b[0])/2,(a[1]+b[1])/2) for a,b in zip(part,part[1:]+part[:1])]
            center=(sum(p[0] for p in part)/len(part),sum(p[1] for p in part)/len(part))
            if self.observe(list(part)+mids+[center],index):return
            # A capsule around one room edge is convex, so vertex containment
            # certifies the whole part, not merely its sampled perimeter.
            distances=[self.distances_at(p) for p in part]
            if any(max(d[i] for d in distances)<=self.margin-NUMERIC_GUARD for i in range(len(self.edges))):
                continue
            radius=max(math.dist(center,p) for p in part)
            if self.outside(center)+radius<=self.margin-NUMERIC_GUARD:
                continue
            if level>=MAX_SUBDIVISION_DEPTH or len(part)==1:
                raise _Unknown('boundary_threshold_uncertain')
            pairs=[(math.dist(part[i],part[j]),i,j) for i in range(len(part)) for j in range(i+1,len(part))]
            _,i,j=max(pairs);m=((part[i][0]+part[j][0])/2,(part[i][1]+part[j][1])/2)
            left=list(part);right=list(part);left[i]=m;right[j]=m
            stack.extend(((tuple(left),level+1),(tuple(right),level+1)))

    def triangle(self,tri,index):
        self.tick()
        key=tuple(sorted(set(tri)))
        if key in self.projections:return
        self.projections.add(key)
        mids=[]
        for a,b in zip(tri,tri[1:]+tri[:1]):
            edge=tuple(sorted((a,b)))
            if edge not in self.observed_edges:
                self.observed_edges.add(edge)
                mids.append(((a[0]+b[0])/2,(a[1]+b[1])/2))
        if self.observe(list(tri)+mids,index):return
        if self.convex:
            # Distance to a convex closed set is convex. Its margin buffer is
            # convex, so actual vertex containment certifies every filled face.
            depths=[self.outside(p) for p in tri]
            if max(depths)<=self.margin-NUMERIC_GUARD:return
        # Repeated projected edges/vertices share distance cache; identical
        # projected triangles are visited only once (e.g. top and bottom faces).
        pieces=[list(key)] if len(key)<3 else [list(tri)]
        for room_tri in self.room_tris:
            next_pieces=[]
            for poly in pieces:
                next_pieces.extend(_subtract(poly,room_tri,self.tick))
            pieces=next_pieces
            if not pieces:return
        for piece in pieces:
            self.certify_piece(piece,index)
            if self.witness is not None:return


def check_boundary_report(op, assets, boundary, mesh_cache=None, depsgraph=None):
    """Return {out_of_bounds, unresolved, evidence}; inputs use world mesh cache.

    Missing/invalid boundary or mesh is explicit uncertainty. The legacy adapter
    returns only proven out-of-bounds; callers requiring acceptance must consume
    unresolved too. Convex-room clearance uses actual vertices, never OBB corners.
    """
    assets=list(assets)
    report={'out_of_bounds':[], 'unresolved':[], 'evidence':[]}
    def unknown(name,reason):
        report['unresolved'].append({'names':[name], 'reason':reason})
    try:
        room,convex,room_tris=_room(boundary)
        margin=float(op.BOUNDARY_MARGIN)
        if not math.isfinite(margin) or margin<0:raise _Unknown('invalid_boundary_margin')
    except _Unknown as error:
        for obj in assets:
            unknown(obj.name,str(error))
        return report
    budget=[0]
    ingestion_total=0
    convex_tests_total=0
    for obj in assets:
        check=_MaterialCheck(room,convex,room_tris,margin,budget)
        reason=None
        method='projected_triangle_containment'
        ingestion=0
        convex_tests=0
        proxy_work=0
        proxy_status=None
        try:
            if mesh_cache is not None and obj.name in mesh_cache:
                verts,tris=mesh_cache[obj.name]
            else:
                if depsgraph is None:
                    import bpy
                    depsgraph=bpy.context.evaluated_depsgraph_get()
                verts,tris=op._world_mesh_data(obj,depsgraph)
            if not verts or not tris:raise _Unknown('missing_boundary_geometry')
            if len(verts)>MAX_MESH_VERTICES or len(tris)>MAX_MESH_TRIANGLES:
                raise _Unknown('boundary_ingestion_limit')
            ingestion=len(verts)+len(tris)
            ingestion_total+=ingestion
            if ingestion_total>MAX_INGESTION_PER_REPORT:
                raise _Unknown('boundary_ingestion_limit')
            xy=[]
            for v in verts:
                coords=tuple(float(c) for c in v)
                if len(coords)!=3 or not all(math.isfinite(c) for c in coords):
                    raise _Unknown('invalid_boundary_geometry')
                xy.append(coords[:2])
            valid=[]
            used={}
            for index,tri in enumerate(tris):
                if len(tri)!=3 or any(not isinstance(i,int) or i<0 or i>=len(xy) for i in tri):
                    raise _Unknown('invalid_boundary_geometry')
                valid.append(tuple(tri))
                for j in tri:
                    used.setdefault(xy[j],index)
            if convex:
                method='convex_used_vertex_certificate'
                convex_tests=len(used)*len(check.edges)
                convex_tests_total+=convex_tests
                if (convex_tests>MAX_CONVEX_EDGE_TESTS_PER_ASSET or
                        convex_tests_total>MAX_CONVEX_EDGE_TESTS_PER_REPORT):
                    raise _Unknown('boundary_convex_work_limit')
                threshold=False
                for point,index in used.items():
                    # Inward halfplanes exactly certify room membership. Outside
                    # distance is to finite edges, preserving round corner buffer.
                    if all(_cross(a,b,point)>=0 for a,b in check.edges):
                        depth=0.
                    else:
                        depth=min(_distance(point,a,b) for a,b in check.edges)
                    if depth>margin+NUMERIC_GUARD and depth>check.depth:
                        check.depth=depth;check.witness=point;check.tri_index=index
                    if depth>margin-NUMERIC_GUARD:
                        threshold=True
                if check.witness is None and threshold:
                    raise _Unknown('boundary_threshold_uncertain')
            else:
                # Only a proven-safe enclosing filled rectangle may eliminate
                # material refinement. A proxy defect/unknown is NOT material
                # evidence. Use an independent small budget so exhausted global
                # refinement does not suppress another asset's safe certificate.
                xmin=min(p[0] for p in used);xmax=max(p[0] for p in used)
                ymin=min(p[1] for p in used);ymax=max(p[1] for p in used)
                rectangle=((xmin,ymin),(xmax,ymin),(xmax,ymax),(xmin,ymax))
                proxy=_MaterialCheck(room,False,room_tris,margin,[0],
                                     work_limit=MAX_PROXY_WORK,report_limit=MAX_PROXY_WORK)
                try:
                    for index,tri in enumerate(((rectangle[0],rectangle[1],rectangle[2]),
                                                (rectangle[0],rectangle[2],rectangle[3]))):
                        proxy.triangle(tri,index)
                        if proxy.witness is not None:break
                    proxy_status='unsafe' if proxy.witness is not None else 'certified_safe'
                except _Unknown:
                    proxy_status='uncertain'
                proxy_work=proxy.work
                if proxy_status=='certified_safe':
                    method='used_vertex_rectangle_certificate'
                else:
                    for i,tri in enumerate(valid):
                        check.triangle(tuple(xy[j] for j in tri),i)
                        if check.witness is not None:break
        except _Unknown as error:
            reason=str(error)
        except Exception as error:
            reason='boundary_geometry_unavailable'
        if check.witness is not None:
            report['out_of_bounds'].append((obj.name,round(check.depth,4)))
            status='out_of_bounds'
        elif reason:
            unknown(obj.name,reason);status='unresolved'
        else:
            status='inside_margin'
        evidence={'names':[obj.name], 'status':status,
                  'method':method, 'margin_m':margin,
                  'ingestion_items':ingestion, 'convex_edge_tests_upper_bound':convex_tests,
                  'work_units':check.work, 'proxy_work_units':proxy_work,
                  'proxy_status':proxy_status, 'unique_projections':len(check.projections),
                  'cached_points':len(check.distances),
                  'cached_projected_edges':len(check.observed_edges)}
        if check.witness is not None:
            evidence.update(witness_xy=list(check.witness),depth_lower_bound_m=check.depth,
                            triangle_index=check.tri_index)
        if reason:evidence['reason']=reason
        report['evidence'].append(evidence)
    report['out_of_bounds'].sort(key=lambda item:-item[1])
    return report
