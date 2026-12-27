"""Optional exact broad phase for meshes with millions of components."""

import ctypes as C
import inspect
from pathlib import Path

import numpy as np
from placement_recorder import physics_geometry as g

lib = C.CDLL(str(Path(__file__).resolve().with_name("bounds.so")))
lib.join_boxes.argtypes = [C.c_void_p, C.c_int, C.c_void_p, C.c_int, C.c_void_p]
lib.join_boxes.restype = C.c_int


def bounds(a):
    if not hasattr(a, "_fast_bounds"):
        a._fast_bounds = np.array(
            [(*c["bounds"][0], *c["bounds"][1]) for c in a.components], dtype="d"
        )
    return a._fast_bounds


def join(x, y):
    for arr in (x, y):
        if arr.shape != (len(arr), 6) or arr.dtype != np.float64 or not arr.flags.c_contiguous:
            raise ValueError("Expected contiguous float64 component bounds (N,6)")
    out = np.empty((2049, 2), np.int32)
    n = lib.join_boxes(x.ctypes.data, len(x), y.ctypes.data, len(y), out.ctypes.data)
    return out[:n].tolist()


def ordered(a, b):
    if len(a.components) * len(b.components) < 10000:
        for i, ca in enumerate(a.components):
            for j, cb in enumerate(b.components):
                if any(
                    ca["bounds"][1][k] < cb["bounds"][0][k] - 1e-7
                    or cb["bounds"][1][k] < ca["bounds"][0][k] - 1e-7
                    for k in range(3)
                ):
                    continue
                yield i, j
    else:
        pairs = join(bounds(a), bounds(b))
        print(
            "spatial index",
            a.name,
            b.name,
            len(a.components),
            len(b.components),
            len(pairs),
            flush=True,
        )
        yield from pairs


def install():
    # Only replace enumeration. Keep the original projection checks, cap, and result.
    orig = g.component_separation
    s = inspect.getsource(orig)
    start = s.index("    for i, ca in enumerate(a.components):")
    end = s.index("            relevant += 1", start)
    s = s[:start] + "    for i,j in ordered(a,b):\n" + s[end:]
    scope = dict(vars(g), ordered=ordered)
    exec(s, scope)
    g.component_separation = scope["component_separation"]
