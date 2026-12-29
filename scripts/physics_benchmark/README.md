# 3DISH Full-Scene Mesh Physics Benchmark

Compare the V1 and V2.1 layouts with the [bundled mesh checker](core/placement_recorder/) and reproduce the V2.1 combined acceptance count. [Results](results/README.md) · [中文报告](results/README_zh.md)

The `v2` fields and command-line argument refer to the second input, now pinned to V2.1 in [revisions.json](revisions.json). For the original V2 comparison, use [the previous benchmark](https://github.com/xccElephant/GALA/tree/a6224b1/scripts/physics_benchmark).

## 1. Recompute Published Metrics (Python 3.10+, stdlib only)

```bash
B=scripts/physics_benchmark
python "$B/summarize.py" "$B/results/reports.jsonl.gz" /tmp/3dish-summary
diff "$B/results/summary.json" /tmp/3dish-summary/summary.json
diff "$B/results/scenes.csv" /tmp/3dish-summary/scenes.csv
python "$B/flagged.py" "$B/results/reports.jsonl.gz" /tmp/3dish-summary/v2_flags.csv
python "$B/combined.py" --out /tmp/3dish-summary
diff "$B/results/combined.csv" /tmp/3dish-summary/combined.csv
python "$B/test_metrics.py"
```

`combined.py` matches every review decision to a scene key, layout SHA-256 and ordered checker findings. It replays the recorded decisions, including visual judgments. To check a fresh run, add `--reports work/results/reports.jsonl.gz`. Missing or changed evidence stops aggregation.

中文复算说明：在仓库根目录执行上面的命令。纯几何指标来自逐场检测结果，联合验收另读取逐项复核记录。复算时逐一核对布局哈希和检查项，沿用已记录的视觉判断。

## 2. Run Synthetic Checker Tests (Blender 5.0.1)

```bash
B=scripts/physics_benchmark
BLENDER=blender  # or path to Blender 5.0.1
"$BLENDER" -b --factory-startup --disable-autoexec -t 1 --python-exit-code 1 -P "$B/test_core.py"
```

## 3. Rerun Full Benchmark from Public Archives

Download the V1 and V2.1 scene archives and Imaginarium assets from Hugging Face, and obtain the [3D-FUTURE meshes](https://tianchi.aliyun.com/specials/promotion/alibaba-3d-scene-dataset) under their upstream license.

```bash
B=scripts/physics_benchmark
BLENDER=blender
ASSETS="$PWD/data/assets"

for tag in v1 v2.1; do
  hf download ChuchengXiang/GALA-Dataset --repo-type dataset --revision "$tag" \
    --include 'scenes/*_scenes.tar.gz' --local-dir "data/$tag"
done
hf download ChuchengXiang/GALA-Dataset assets/imaginarium_assets.tar.gz \
  --repo-type dataset --revision v2.1 --local-dir data/v2.1
mkdir -p "$ASSETS/Imaginarium"
tar -xzf data/v2.1/assets/imaginarium_assets.tar.gz -C "$ASSETS/Imaginarium"
```

Expected asset paths:

```text
$ASSETS/Imaginarium/imaginarium_assets/<jid>/<jid>.fbx
$ASSETS/3D-FRONT/3D-FUTURE-model/<jid>/raw_model.obj
```

**Smoke test** (one scene pair per source, verified against the published archive):

```bash
python "$B/compare.py" --v1 data/v1 --v2 data/v2.1 --assets "$ASSETS" \
  --blender "$BLENDER" --work work --smoke
```

**Full run** (with optional C++14 spatial index for dense scenes):

```bash
c++ -O3 -std=c++14 -fPIC -shared "$B/bounds.cc" -o "$B/bounds.so"
"$BLENDER" -b --factory-startup --disable-autoexec -t 1 \
  --python-exit-code 1 -P "$B/test_index.py"
python "$B/compare.py" --v1 data/v1 --v2 data/v2.1 --assets "$ASSETS" \
  --blender "$BLENDER" --work work --workers 2 --dense-workers 1
diff "$B/results/scenes.csv" work/results/scenes.csv
```

## Metric Definitions

Each scene is reconstructed with a flat floor at `z = 0`, 10 cm outward boundary walls, and full asset meshes, then evaluated with `check_physics_report(profile="centimeter", acceptance="basic")`:

- **Tolerances**: 1 cm for contact, penetration, floor intrusion, and gravity support (upward normal `z >= 0.5`); 2 cm for room boundary and ceiling height.
- **Geometry pass** requires no alerts and no pending checks.
- **Any alert** counts each scene once for penetration, missing support, floor intrusion or a boundary violation.
- **Combined acceptance** includes geometry passes and scenes where every finding was resolved through additional checks or visual review. The review covers mesh separation, support, mounting, boundaries and flexible contacts such as rugs.
