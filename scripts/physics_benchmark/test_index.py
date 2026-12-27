"""Blender regression tests for exact candidate enumeration, including the evidence cap."""

import os
import sys
from pathlib import Path

import numpy as np

sys.path[:0] = [str(Path(__file__).resolve().parent), os.environ["CHECKER_PARENT"]]
import component_index
from placement_recorder.physics_config import checker_info


def main():
    rng = np.random.default_rng(101)
    for n in [0, 1, 10, 30, 110, 1200]:
        for extent in [0.0, 0.01, 1.0]:
            x = rng.uniform(-1, 1, (n, 6))
            y = rng.uniform(-1, 1, (111, 6))
            x[:, 3:] = x[:, :3] + extent
            y[:, 3:] = y[:, :3] + extent
            if n:
                x[0, 3:] = y[0, :3] - 1e-7
            mask = ~((x[:, None, 3:] < y[:, :3] - 1e-7) | (y[:, 3:] < x[:, None, :3] - 1e-7)).any(
                -1
            )
            assert component_index.join(x, y) == np.argwhere(mask)[:2049].tolist()
    p = np.tile([0.0, 0.0, 0.0, 1.0, 1.0, 1.0], (65, 1))
    assert component_index.join(p, p) == [[i // 65, i % 65] for i in range(2049)]
    print("19 index tests passed", checker_info()["source_sha256"])


if __name__ == "__main__":
    main()
