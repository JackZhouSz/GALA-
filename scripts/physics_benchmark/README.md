# 3DISH Full-Scene Mesh Physics Benchmark

Standalone benchmark and [bundled headless checker](core/placement_recorder/) for comparing 3DISH V1 and V2 scene layouts in Blender. See [results/README.md](results/README.md) for the published V1 vs. V2 comparison.

## 1. Recompute Published Metrics (Python 3.10+, stdlib only)

```bash
B=scripts/physics_benchmark
python "$B/summarize.py" "$B/results/reports.jsonl.gz" /tmp/3dish-summary
diff "$B/results/summary.json" /tmp/3dish-summary/summary.json
diff "$B/results/scenes.csv" /tmp/3dish-summary/scenes.csv
python "$B/flagged.py" "$B/results/reports.jsonl.gz" /tmp/3dish-summary/v2_flags.csv
python "$B/test_metrics.py"
```

## 2. Run Synthetic Checker Tests (Blender 5.0.1)

```bash
B=scripts/physics_benchmark
BLENDER=blender  # or path to Blender 5.0.1
"$BLENDER" -b --factory-startup --disable-autoexec -t 1 --python-exit-code 1 -P "$B/test_core.py"
```

## 3. Rerun Full Benchmark from Public Archives

Download the V1/V2 scene archives and Imaginarium assets from Hugging Face, and obtain the [3D-FUTURE meshes](https://tianchi.aliyun.com/specials/promotion/alibaba-3d-scene-dataset) under their upstream license:

```bash
B=scripts/physics_benchmark
BLENDER=blender
ASSETS="$PWD/data/assets"

for tag in v1 v2; do
  hf download ChuchengXiang/GALA-Dataset --repo-type dataset --revision "$tag" \
    --include 'scenes/*_scenes.tar.gz' --local-dir "data/$tag"
done
hf download ChuchengXiang/GALA-Dataset assets/imaginarium_assets.tar.gz \
  --repo-type dataset --revision v2 --local-dir data/v2
mkdir -p "$ASSETS/Imaginarium"
tar -xzf data/v2/assets/imaginarium_assets.tar.gz -C "$ASSETS/Imaginarium"
```

Expected asset paths:

```text
$ASSETS/Imaginarium/imaginarium_assets/<jid>/<jid>.fbx
$ASSETS/3D-FRONT/3D-FUTURE-model/<jid>/raw_model.obj
```

**Smoke test** (one scene pair per source, verified against the published archive):

```bash
python "$B/compare.py" --v1 data/v1 --v2 data/v2 --assets "$ASSETS" \
  --blender "$BLENDER" --work work --smoke
```

**Full run** (with optional C++14 spatial index for dense scenes):

```bash
c++ -O3 -std=c++14 -fPIC -shared "$B/bounds.cc" -o "$B/bounds.so"
"$BLENDER" -b --factory-startup --disable-autoexec -t 1 \
  --python-exit-code 1 -P "$B/test_index.py"
python "$B/compare.py" --v1 data/v1 --v2 data/v2 --assets "$ASSETS" \
  --blender "$BLENDER" --work work --workers 2 --dense-workers 1
diff "$B/results/scenes.csv" work/results/scenes.csv
```

## Metric Definitions

Each scene is reconstructed with a flat floor at `z = 0`, 10 cm outward boundary walls, and full asset meshes, then evaluated with `check_physics_report(profile="centimeter", acceptance="basic")`:

- **Tolerances**: 1 cm for contact, penetration, floor intrusion, and gravity support (upward normal `z >= 0.5`); 2 cm for room boundary and ceiling height.
- **Auto-passed (geometry only)**: Whole scene accepted automatically with no detected issue or visual review item.
- **Needs visual check**: No repair-level issue, but contains geometry left for visual review (e.g., <1 cm shallow contact, open-surface mesh, or soft contact).
- **Needs repair**: At least one penetration (incl. walls), floating/unsupported object, or out-of-bounds object.
- **Any detected issue**: Union of `Needs repair` and `z = 0` floor intrusions exceeding 1 cm.
