# GALA headless physics core

This directory contains the subset of placement_recorder 1.8.2 (source commit `9f4747bece03bca92c406499fdef0870d55fd6f0`) used for the [3DISH benchmark](../README.md). The eleven `physics_*.py` modules are byte-identical to the evaluation sources. The trimmed `placement_recorder/__init__.py` keeps the Blender methods and helper used to read the scene, build world geometry, check bounds, sample contacts and invoke the checker. These functions were compared by syntax tree against the original. Blender supplies `bpy`, `mathutils` and NumPy. Run through the benchmark scripts. There is no Blender add-on registration step.

The source digest covers `__init__.py` and the eleven physics modules. [checker_versions.py](../checker_versions.py) pins the archive and bundled digests separately. Each new report retains the digest of the actual package used. [summarize.py](../summarize.py) validates the entire run against one digest. The original Blender add-on can optionally be selected with `--checker-parent` for comparisons with a pinned legacy installation.

- [Entry point](placement_recorder/physics_check.py) and [centimetre profile](placement_recorder/physics_basic.py)
- [Triangle and material checks](placement_recorder/physics_collision.py) and [component burial](placement_recorder/physics_burial.py)
- [Support](placement_recorder/physics_support.py), [wall attachment](placement_recorder/physics_wall_attachment.py) and [room boundary](placement_recorder/physics_boundary.py)
- [Decision rules](placement_recorder/physics_policy.py) and [thresholds](placement_recorder/physics_config.py)

The benchmark uses the source repository's code license. Mesh assets are distributed separately under the applicable dataset terms.
