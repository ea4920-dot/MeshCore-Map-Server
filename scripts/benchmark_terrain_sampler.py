#!/usr/bin/env python3
"""Compare legacy Rasterio per-point sampling with bounded window sampling.

Synthetic benchmark only. Use the existing full C3 request profiler to measure
end-to-end planning performance on real terrain after installing Stage 1.
"""
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from rasterio.warp import transform

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from planning.repeater_planner import _TerrainWorkBudget, _sample_path_elevations


def main():
    values = np.arange(512 * 512, dtype="float32").reshape(512, 512)
    memory = MemoryFile()
    dataset = memory.open(
        driver="GTiff", width=512, height=512, count=1,
        dtype="float32", crs="EPSG:27700",
        transform=from_origin(300000, 200000, 50, 50),
    )
    dataset.write(values, 1)
    try:
        cells = [(i * 37 % 512, i * 97 % 512) for i in range(10000)]
        projected = [dataset.transform * (col + .5, row + .5) for row, col in cells]
        lon, lat = transform(dataset.crs, "EPSG:4326",
                             [p[0] for p in projected], [p[1] for p in projected])
        points = list(zip(lat, lon))
        results = {}
        for mode in ("legacy", "window"):
            elapsed = []
            for _ in range(3):
                budget = _TerrainWorkBudget(maximum=1_000_000)
                start = time.perf_counter()
                with patch.dict(os.environ, {"RF_TERRAIN_SAMPLER": mode}):
                    output = _sample_path_elevations([dataset], points, budget=budget)
                elapsed.append(time.perf_counter() - start)
            results[mode] = output
            print(f"{mode}: best of 3 = {min(elapsed):.3f}s; all = {[round(t, 3) for t in elapsed]}")
        if results["legacy"] != results["window"]:
            raise SystemExit("FAIL: terrain elevations differ")
        print("PASS: 10,000 synthetic elevations match exactly")
    finally:
        dataset.close()
        memory.close()


if __name__ == "__main__":
    main()
