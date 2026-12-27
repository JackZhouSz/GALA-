# 3DISH full-scene mesh benchmark

Compare the released V1 and V2 layouts with Blender and the same placement checker. This benchmark runs on the annotated scenes. No model inference, relation score, or visual waivers enter the metrics. For the published benchmark, see [results](results/summary.json) and the [paired scene counts](results/scenes.csv).

## Recompute the metrics from the published decisions

From the repository root, run the following with Python 3.10 or newer. This step uses only the standard library.

```bash
B=scripts/physics_benchmark
python "$B/summarize.py" "$B/results/reports.jsonl.gz" /tmp/3dish-summary
diff "$B/results/summary.json" /tmp/3dish-summary/summary.json
python "$B/flagged.py" "$B/results/reports.jsonl.gz" /tmp/3dish-summary/v2_flags.csv
python "$B/test_metrics.py"
```

Each compressed JSON line covers one source and scene ID. Each version includes the SHA-256 of the layout JSON in the public archive, mesh count, repair candidates (`hard`), evidence tasks (`review`), duplicate pairs, and runtime. Names identify instances within a version. The scene is the pairing unit because cleanup can change object counts and order. The [V2 review list](results/v2_flags.csv) places newly flagged scenes first. The rug name hint is only a label search, with no effect on scoring. The summary rejects missing scenes, duplicate IDs, inconsistent decisions, invalid meshes and mismatched checker IDs.

## Run the geometry check again

Use Blender 5.0.1, the geometry templates built from the original models, and placement checker 1.8.2 (2026.12.25.1). The original run used CPU-only Blender on Linux, with one thread per process. The checker source identifier is recorded in the results. Keep V1, V2 and working data in separate directories. The program reads only the four `*_scenes.tar.gz` archives from each release. It matches the unrotated `filtered_scenes` by source and scene ID. It checks each version separately, including objects without captions.

```bash
for tag in v1 v2; do
  hf download ChuchengXiang/GALA-Dataset --repo-type dataset --revision "$tag" \
    --include 'scenes/*_scenes.tar.gz' --local-dir "data/$tag"
done
python "$B/prepare.py" --v1 data/v1 --v2 data/v2 --out work
```

Set up the [GALA assets](https://huggingface.co/datasets/ChuchengXiang/GALA-Dataset) under `ASSETS/Imaginarium/imaginarium_assets/<jid>/<jid>.fbx` and `ASSETS/3D-FRONT/3D-FUTURE-model/<jid>/raw_model.obj`. Obtain the 3D-FUTURE meshes from the upstream provider under its license. The script uses the repository's Blender importer. The point-cloud files alone are insufficient. No original mesh assets are redistributed with this benchmark.

The full Blender pass currently requires access to the separate [placement_recorder repository](https://github.com/xccElephant/placement_recorder). The published reports and their summary code can be used without that dependency. Pin the checker before launching Blender.

```bash
CHECKER="$PWD/checker"
git clone https://github.com/xccElephant/placement_recorder "$CHECKER/placement_recorder"
git -C "$CHECKER/placement_recorder" checkout --detach 9f4747bece03bca92c406499fdef0870d55fd6f0
BLENDER=/path/to/blender
ASSETS=/path/to/datasets
```


For assets with millions of components we used this optional acceleration. Compile the index before the first run.

```bash
c++ -O3 -std=c++14 -fPIC -shared "$B/bounds.cc" -o "$B/bounds.so"
CHECKER_PARENT="$CHECKER" "$BLENDER" -b --factory-startup --disable-autoexec -t 1 \
  --python-exit-code 1 -P "$B/test_index.py"
```

This index replaces only the nested enumeration in `component_separation` at runtime. It preserves the order of component pairs, the original 0.1 micrometre bounding box guard and the 2,049th-candidate stop condition. The actual projection and material tests remain in the checker. The checker source digest identifies the underlying Python package, and the `index` flag records use of the runtime optimization. Without this index, a few scenes may exceed the per-batch time limit. The standard Linux `smallpages.c` launcher is optional. Compiling it and setting `WRAPPER` to its absolute path disables transparent huge pages for Blender children.

```bash
python "$B/compare.py" --v1 data/v1 --v2 data/v2 --assets "$ASSETS" \
  --checker-parent "$CHECKER" --blender "$BLENDER" --work work \
  --workers 2 --dense-workers 1
python "$B/index_check.py" work
```

Start with a fresh working directory. Reuse it only to resume the same inputs, assets and checker version. Some dense scenes require tens of GB per worker. The dispatcher retries missing outputs individually. A partial run cannot generate the published summary. Raw Blender logs stay in `work/logs`. The temporary working directory can be large.

## What the metrics measure

Each scene is reconstructed with its own center, dimensions, XYZ Euler rotation, room height and boundary. We add a flat floor at z = 0 and build 10 cm walls outward along the boundary. We pass mesh objects to `check_physics_report(profile="centimeter", acceptance="basic")`. The same source templates are used on both sides, and the per-scene cache reuses a mesh only for an exact match of vertices and triangle indices in world space. There are no exemptions based on version, model predictions, or previous visual reviews.

- **Direct pass** means the checker accepted the whole scene with no pending evidence or repair candidates.
- **Repair candidate** means at least one penetration, missing upward support or out-of-bounds candidate. This includes scenes with additional evidence tasks.
- **Evidence only** means no repair candidate and at least one evidence task. Open surfaces, soft contacts, support or boundary uncertainty and component gaps often require additional evidence.
- **Four physical flags** is a separate, overlapping measure. It includes all repair candidates and floor intrusions exceeding 1 cm. The plugin reports these intrusions as reference-floor evidence. Here the reference is known because every room has a reconstructed plane at z = 0. The plugin's original status remains unchanged.
- Penetrations count pairs including contacts with walls. The support and boundary columns count objects. The room boundary margin is 2 cm. The contact, penetration and gravity tolerances are 1 cm. An upward gravity contact requires normal z at least 0.5. The room-height check is included in out-of-bounds. Template geometry and floating-point tolerances matter at thresholds.

In the summary, `total_v1` and `total_v2` sum raw counts. The scene columns count each scene at most once per metric. The transition counts describe presence of that metric in V1 only, V2 only, both, or neither. A transition out of the candidate bucket may still require review. Only a direct pass is an automatic acceptance. These rates describe checker output, not independently measured physical accuracy or dynamic stability. Compare changes within the same metric and do not add overlapping issue categories.
