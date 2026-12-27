# 3DISH full-scene mesh benchmark

Compare the released V1 and V2 layouts with Blender and the same placement checker. This benchmark runs on the annotated scenes. No model inference, relation score, or visual waivers enter the metrics. The [headless checker](core/placement_recorder/) is included here. No separate add-on or private repository is required. See the [published results](results/README.md) and [paired scene counts](results/scenes.csv).

## Recompute the metrics from the published decisions

From the repository root, run the following with Python 3.10 or newer. This step uses only the standard library.

```bash
B=scripts/physics_benchmark
python "$B/summarize.py" "$B/results/reports.jsonl.gz" /tmp/3dish-summary
diff "$B/results/summary.json" /tmp/3dish-summary/summary.json
diff "$B/results/scenes.csv" /tmp/3dish-summary/scenes.csv
python "$B/flagged.py" "$B/results/reports.jsonl.gz" /tmp/3dish-summary/v2_flags.csv
python "$B/test_metrics.py"
```

Each compressed JSON line covers one source and scene ID. Each version includes the SHA-256 of the layout JSON in the public archive, mesh count, repair candidates (`hard`), evidence tasks (`review`), duplicate pairs, and runtime. Names identify instances within a version. The scene is the pairing unit because cleanup can change object counts and order. The [V2 review list](results/v2_flags.csv) places newly flagged scenes first. The rug name hint is only a label search, with no effect on scoring. The summary rejects missing scenes, duplicate IDs, inconsistent decisions, invalid meshes and mismatched checker IDs.

## Test the checker without datasets

Run from the GALA repository root with Blender 5.0.1. The tests construct meshes in a new background process and exercise support, floor intrusion, room boundaries, an unsupported stack, solid burial and an open cabinet.

```bash
B=scripts/physics_benchmark
BLENDER=blender  # or the path to the Blender 5.0.1 executable
"$BLENDER" -b --factory-startup --disable-autoexec -t 1 --python-exit-code 1 -P "$B/test_core.py"
```

## Rebuild the scenes and rerun the benchmark

Use Python 3.10+, Blender 5.0.1 and the Hugging Face CLI. The original run used CPU-only Blender on Linux. No training framework, model weights or GPU are needed. The benchmark verifies the eight pinned archive checksums, reads the unrotated `filtered_scenes` and pairs them by source and scene ID. It includes objects without captions.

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

Obtain the [3D-FUTURE meshes](https://tianchi.aliyun.com/specials/promotion/alibaba-3d-scene-dataset) under their upstream license. The GALA importer expects the following paths. Point clouds alone cannot reproduce mesh checks.

```text
$ASSETS/Imaginarium/imaginarium_assets/<jid>/<jid>.fbx
$ASSETS/3D-FRONT/3D-FUTURE-model/<jid>/raw_model.obj
```

First check one fixed pair per source. This imports 54 source/asset combinations and compares all eight decisions, candidate lists, evidence tasks and input hashes with the published archive. Use a fresh work directory for each smoke test.

```bash
python "$B/compare.py" --v1 data/v1 --v2 data/v2 --assets "$ASSETS" \
  --blender "$BLENDER" --work work --smoke
```

For the full run, build the optional spatial index as in the published evaluation. Without it, a few scenes with millions of mesh components may exceed the timeout. The example uses a C++14 compiler on Linux or macOS.

```bash
c++ -O3 -std=c++14 -fPIC -shared "$B/bounds.cc" -o "$B/bounds.so"
"$BLENDER" -b --factory-startup --disable-autoexec -t 1 \
  --python-exit-code 1 -P "$B/test_index.py"
python "$B/compare.py" --v1 data/v1 --v2 data/v2 --assets "$ASSETS" \
  --blender "$BLENDER" --work work --workers 2 --dense-workers 1
python "$B/index_check.py" work
diff "$B/results/scenes.csv" work/results/scenes.csv
```

On some macOS installations Blender's NumPy may emit `matmul` warnings during vertex projection. In our four-pair smoke test all projections were finite and agreed with an independent dot product to within 2 × 10⁻¹⁵ m. Check the smoke-test results and investigate any mismatches before running at scale.

The smoke test uses `work/smoke` separately. Only resume a full run with the same inputs, assets and checker. Dense scenes can require tens of GB per worker. Failed batches are retried individually, and incomplete runs cannot generate a full summary. Inspect `work/logs` for import errors. Small differences in mesh versions or numerical precision near thresholds can affect results. Compare the per-scene CSV. Timings and checker fingerprints can differ between runs.

### Version and acceleration details

The [bundled source](core/README.md) contains the physics modules from checker 1.8.2 (2026.12.25.1) and the Blender entry points used by the benchmark. It omits UI and recording code, so it has a distinct source fingerprint. The original full-run archive is unchanged. Aggregation accepts either pinned fingerprint and rejects mixed runs.

The spatial index replaces only nested enumeration in `component_separation` at runtime. It preserves component-pair order, the 0.1 micrometre bounding-box guard and the 2,049th-candidate stop condition. Projection and material tests remain in the checker. Reports record acceleration in the `index` field. On Linux, compiling `smallpages.c` and setting `WRAPPER` to its absolute path optionally disables transparent huge pages for Blender children.

## What the metrics measure

Each scene is reconstructed with its own center, dimensions, XYZ Euler rotation, room height and boundary. We add a flat floor at z = 0 and build 10 cm walls outward along the boundary. We pass mesh objects to `check_physics_report(profile="centimeter", acceptance="basic")`. The same source templates are used on both sides, and the per-scene cache reuses a mesh only for an exact match of vertices and triangle indices in world space. There are no exemptions based on version, model predictions, or previous visual reviews.

- **Direct pass** means the checker accepted the whole scene with no pending evidence or repair candidates.
- **Repair candidate** means at least one penetration, missing upward support or out-of-bounds candidate. This includes scenes with additional evidence tasks.
- **Evidence only** means no repair candidate and at least one evidence task. Open surfaces, soft contacts, support or boundary uncertainty and component gaps often require additional evidence.
- **Four physical flags** is a separate, overlapping measure. It includes all repair candidates and floor intrusions exceeding 1 cm. The plugin reports these intrusions as reference-floor evidence. Here the reference is known because every room has a reconstructed plane at z = 0. The plugin's original status remains unchanged.
- Penetrations count pairs including contacts with walls. The support and boundary columns count objects. The room boundary margin is 2 cm. The contact, penetration and gravity tolerances are 1 cm. An upward gravity contact requires normal z at least 0.5. The room-height check is included in out-of-bounds. Template geometry and floating-point tolerances matter at thresholds.

In the summary, `total_v1` and `total_v2` sum raw counts. The scene columns count each scene at most once per metric. The transition counts describe presence of that metric in V1 only, V2 only, both, or neither. A transition out of the candidate bucket may still require review. Only a direct pass is an automatic acceptance. These rates describe checker output, not independently measured physical accuracy or dynamic stability. Compare changes within the same metric and do not add overlapping issue categories.
