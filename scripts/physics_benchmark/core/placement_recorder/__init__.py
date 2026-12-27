"""Headless physics entry point from placement_recorder 1.8.2 (9f4747b)."""

import bpy

def get_roadside_building_names():
    """返回当前场景中所有"路段两边"模板白模建筑的物体名称（按名称前缀匹配，
    不依赖固定数量——建筑数量随地板深度自适应）。供结构件清单/物理碰撞体/
    导出 structures 列表共用，避免各处各写一份固定名单导致建筑数量变化后失配。"""
    return [obj.name for obj in bpy.data.objects
            if obj.name.startswith('Building_Left_') or obj.name.startswith('Building_Right_')]

class PLACEMENT_OT_export_merged:

    @staticmethod
    def get_floor_boundary():
        """从场景中的 Floor 物体获取房间边界坐标（多边形顶点列表）。
        "路段两边"模板的 Floor 是拼接网格（主体条 + 两侧延伸到建筑外沿的"翼"，
        用来消除建筑周边的地面空隙），若直接取整个网格的 bounding box 会把建筑
        占地也算进放置边界；因此优先读取创建时记录的 boundary_polygon 自定义
        属性——它是绕开每栋建筑实际占地范围的阶梯状多边形，覆盖主体条+两侧地板
        "翼"的全部可放置区域（建筑之间/建筑与人行道之间的空地仍然算作可放置区域，
        只精确排除建筑本身占的地面）。没有该属性时（室内/室外模板，Floor 本身
        就是单一矩形）再回退到整体 bounding box。"""
        import mathutils
        floor = bpy.data.objects.get('Floor')
        if not floor:
            return None

        flat_polygon = floor.get('boundary_polygon')
        if flat_polygon is not None:
            flat = list(flat_polygon)
            if len(flat) >= 6 and len(flat) % 2 == 0:
                # 注意：boundary_polygon 里存的已经是世界单位坐标（相对于 Floor 局部
                # 原点），只需要叠加物体当前的世界位移，不能再套用 matrix_world 的
                # 缩放（拼接网格本身的 object.scale 就是 width/depth，那是给网格局部
                # 坐标用的，这里的多边形坐标已经是"真实米数"，重复缩放会出错）。
                center = floor.matrix_world.translation
                return [
                    [round(flat[i] + center.x, 4), round(flat[i + 1] + center.y, 4)]
                    for i in range(0, len(flat), 2)
                ]

        bbox_corners = [floor.matrix_world @ mathutils.Vector(corner) for corner in floor.bound_box]

        xs = [c.x for c in bbox_corners]
        ys = [c.y for c in bbox_corners]
        min_x, max_x = round(min(xs), 4), round(max(xs), 4)
        min_y, max_y = round(min(ys), 4), round(max(ys), 4)
        return [
            [min_x, min_y],
            [max_x, min_y],
            [max_x, max_y],
            [min_x, max_y],
        ]

    BASE_STRUCT_NAMES = {'Floor', 'Ceiling', 'Wall_Back', 'Wall_Left', 'Wall_Right', 'Road'}

    @classmethod
    def get_struct_names(cls):
        """结构件名称集合：固定的地面/墙/天花板/马路 + 当前场景中动态数量的
        路段白模建筑（建筑也应算作结构件——参与穿模/悬空物理校验、落定模拟碰撞体、
        以及导出 JSON 的 structures 列表，而不是被当成可摆放资产）。"""
        return cls.BASE_STRUCT_NAMES | set(get_roadside_building_names())

    from .physics_config import PROFILES as _PHYSICS_PROFILES

    PENETRATION_TOL = _PHYSICS_PROFILES['centimeter'].penetration

    FLOOR_PENETRATION_TOL = _PHYSICS_PROFILES['centimeter'].floor_penetration

    FLOATING_TOL = _PHYSICS_PROFILES['centimeter'].gravity_contact

    SUPPORT_MARGIN = _PHYSICS_PROFILES['centimeter'].support_margin

    WALL_CONTACT_TOL = _PHYSICS_PROFILES['centimeter'].attachment_contact

    CONTACT_NEIGHBOR_MARGIN = 0.05  # 侧向接触检测的邻居粗筛半径：AABB 在三维上互相靠近到这个

    BOUNDARY_MARGIN = 0.02    # 候选checker对真实三角面水平投影使用2cm边界裕度；墙碰撞独立检查

    @staticmethod
    def _world_mesh_data(obj, depsgraph):
        """返回 (世界坐标顶点列表, 三角面索引列表)，失败返回 (None, None)
        注意：必须三角化，否则 BVHTree.overlap 对四边形/多边形面会漏检"""
        try:
            obj_eval = obj.evaluated_get(depsgraph)
            me = obj_eval.to_mesh()
        except Exception:
            return None, None
        if me is None or len(me.polygons) == 0:
            try:
                obj_eval.to_mesh_clear()
            except Exception:
                pass
            return None, None
        me.calc_loop_triangles()
        mw = obj.matrix_world
        verts = [mw @ v.co for v in me.vertices]
        tris = [tuple(t.vertices) for t in me.loop_triangles]
        try:
            obj_eval.to_mesh_clear()
        except Exception:
            pass
        return verts, tris

    @staticmethod
    def _bottom_contact_samples(verts, grid_cells=15):
        """把物体（世界坐标）的 XY 轮廓划成 grid_cells × grid_cells 的网格，每个格子
        只保留该格子内 Z 最低的那一个顶点，作为该区域"真正可能接触支撑面"的候选点。

        为什么不能用"只取全局最低点附近 1cm 高度带"的旧方法：那种方法在长条形/倾斜
        物体上只会采到最低的那一个角，会把"一端翘起悬空、靠另一端一个点撬住"的跷板
        情况误判成"没有悬空"（全局最低点确实贴住了，min_gap 很小，但另一大半底面在飘）。

        为什么不能简单地按"法线朝下"筛选顶点：圆柱/弧形底面（比如枪管）本身就只有一条
        线接触支撑面，法线朝下的那一大片侧面顶点全都会比真正的接触线高出一截，会把
        正常搭稳的物体误判成悬空。按 XY 网格分区、每格只留最低点，天然避开这个问题——
        每个区域只关心"这一片范围内最可能碰到支撑面的那个点"，不管它属于哪个面。"""
        xs = [v.x for v in verts]
        ys = [v.y for v in verts]
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)
        cell_x = max((x_max - x_min) / grid_cells, 1e-6)
        cell_y = max((y_max - y_min) / grid_cells, 1e-6)
        buckets = {}
        for v in verts:
            ix = min(int((v.x - x_min) / cell_x), grid_cells - 1)
            iy = min(int((v.y - y_min) / cell_y), grid_cells - 1)
            key = (ix, iy)
            cur = buckets.get(key)
            if cur is None or v.z < cur.z:
                buckets[key] = v
        return list(buckets.values())

    @classmethod
    def _bottom_surface_samples(cls, verts, tris, grid_cells=15, max_bounces=10,
                                max_samples=300):
        """返回覆盖细结构和稀疏大平面的真实底面样本。

        顶点分桶候选必须保留：固定网格中心容易漏掉比格子更窄的桌腿、脚尖。仅靠顶点
        候选也不够：书、纸箱这类大平面常只有边角顶点，支撑物托住平面中部时会完全
        漏采。这里把两者合并：先保留全部顶点候选，再从每个 XY 格中心向下穿透目标
        网格，补足大平面内部的底面列。

        每条射线取最后一次命中，修正内部隔板或上层装饰造成的错误 Z；不按法线筛选，
        避免漏掉圆锥脚尖。总样本数限制为 max_samples，内部样本超限时均匀抽取，原有
        顶点样本不丢失。
        """
        if grid_cells < 1:
            raise ValueError("grid_cells 必须至少为 1")
        if max_bounces < 1:
            raise ValueError("max_bounces 必须至少为 1")
        if max_samples < grid_cells * grid_cells:
            raise ValueError(
                "max_samples 不能小于 grid_cells²，否则无法保留全部顶点候选")
        import mathutils
        from mathutils.bvhtree import BVHTree
        vertex_candidates = cls._bottom_contact_samples(
            verts, grid_cells=grid_cells)
        if not vertex_candidates or not tris:
            return []
        try:
            self_bvh = BVHTree.FromPolygons(verts, tris, all_triangles=True)
        except Exception:
            return []
        z_top = max(v.z for v in verts) + 0.01
        down = mathutils.Vector((0.0, 0.0, -1.0))

        def trace_bottom(x, y):
            origin = mathutils.Vector((x, y, z_top))
            last_exit = None
            for _ in range(max_bounces):
                loc, _nrm, _idx, _dist = self_bvh.ray_cast(origin, down)
                if loc is None:
                    break
                last_exit = loc.copy()
                origin = loc + down * 1e-4
            return last_exit

        vertex_samples = []
        for candidate in vertex_candidates:
            hit = trace_bottom(candidate.x, candidate.y)
            vertex_samples.append(hit if hit is not None else candidate)

        xs = [v.x for v in verts]
        ys = [v.y for v in verts]
        x_min, x_max = min(xs), max(xs)
        y_min, y_max = min(ys), max(ys)
        interior_samples = []
        for ix in range(grid_cells):
            x = x_min + (ix + 0.5) * (x_max - x_min) / grid_cells
            for iy in range(grid_cells):
                y = y_min + (iy + 0.5) * (y_max - y_min) / grid_cells
                hit = trace_bottom(x, y)
                if hit is not None:
                    interior_samples.append(hit)

        occupied_xy = {
            (round(point.x, 9), round(point.y, 9))
            for point in vertex_samples
        }
        interior_samples = [
            point for point in interior_samples
            if (round(point.x, 9), round(point.y, 9)) not in occupied_xy
        ]
        slots = max(0, max_samples - len(vertex_samples))
        if len(interior_samples) > slots:
            if slots == 1:
                interior_samples = [interior_samples[len(interior_samples) // 2]]
            elif slots == 0:
                interior_samples = []
            else:
                last = len(interior_samples) - 1
                interior_samples = [
                    interior_samples[round(i * last / (slots - 1))]
                    for i in range(slots)
                ]
        return vertex_samples + interior_samples

    @staticmethod
    def _surface_centroid_xy(verts, tris, fallback_xy):
        """表面积加权中心的 XY 投影；退化时返回 fallback_xy。

        开放网格也可计算此几何中心，但只有额外的均匀薄壳质量假设才近似质心。
        本方法没有密度、厚度、内部结构或摩擦数据；其支撑判据属于稳定性近似，
        不能仅因该投影偏出接触凸包就断言物体会倾倒。
        """
        import mathutils
        total = 0.0
        acc = mathutils.Vector((0.0, 0.0, 0.0))
        for a, b, c in tris:
            va, vb, vc = verts[a], verts[b], verts[c]
            area = (vb - va).cross(vc - va).length / 2.0
            if area <= 0.0:
                continue
            total += area
            acc += (va + vb + vc) / 3.0 * area
        if total <= 1e-9:
            return fallback_xy
        acc /= total
        return (acc.x, acc.y)

    @staticmethod
    def _support_area_ok(contact_xy, centroid_xy, margin):
        """判断 contact_xy（贴住支撑面的采样点，在 XY 平面上的坐标）围出的范围，
        是否能"罩住"物体的重心投影 centroid_xy（允许 margin 的容差）。

        这是判断"是否真正稳稳支撑住"的关键，而不是简单看贴合面积占底面积的比例：
        像货架这类只靠 4 条腿落地的框架结构，贴合面积占整体底面积的比例很小（大半
        底面其实是悬空的层板，那是设计如此，不是悬空缺陷），但只要 4 条腿围出的范围
        能罩住重心，物体依然稳稳站立；而像翘起一侧的物体那样，只有一条边缘贴住、
        重心明显偏出这条边缘之外，才是真正需要判定为不稳定/悬空的姿态。
        """
        from .physics_support import _support_area_ok
        return _support_area_ok(contact_xy, centroid_xy, margin)

    @classmethod
    def check_out_of_bounds(cls, asset_objs, boundary=None, mesh_cache=None, depsgraph=None,
                            detailed=False):
        """Actual projected material containment with the existing 2cm margin.

        Default returns the legacy sorted [(name, witness_depth_m), ...] list.
        detailed=True returns out_of_bounds, unresolved and evidence; acceptance
        callers must consume uncertainty rather than interpreting [] as clear.
        Missing geometry/boundary never establishes a placement defect.
        """
        from .physics_boundary import check_boundary_report
        if boundary is None:
            boundary = cls.get_floor_boundary()
        report = check_boundary_report(cls, asset_objs, boundary, mesh_cache, depsgraph)
        return report if detailed else report['out_of_bounds']

    @classmethod
    def check_physics_report(cls, context, asset_objs, *, geometry_cache=None, profile=None, acceptance=None):
        """Default to basic centimetre checks. Pass acceptance='strict' for the original gate."""
        from .physics_check import check_scene
        return check_scene(cls, context, asset_objs, geometry_cache=geometry_cache,
                           profile=profile, acceptance=acceptance)
