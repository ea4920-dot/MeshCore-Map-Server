#!/usr/bin/env python3
"""Reproducible C3 screening-grid comparison (NOT an RF/DEM benchmark).

Measures grid construction and cell count at legacy and Phase 2 resolutions.
No RF propagation, terrain sampling, packet evidence, or candidate ranking runs.
"""
import argparse
import json
import math
import time
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rf.coverage_grid import generate_coverage_grid
from planning.screening_policy import target_screening_cells

AREAS = {
    "small": {"south": 51.52, "north": 51.61, "west": -1.83, "east": -1.67},
    "wide": {"south": 51.55, "north": 51.75, "west": -1.95, "east": -1.60},
}


def resolution(area_km2, target):
    return max(1000, math.ceil(math.sqrt(area_km2 / target)) * 1000)


def measure_grid(bounds, cell_size):
    start = time.perf_counter()
    grid = generate_coverage_grid(bounds, cell_size, max_cells=1000, include_geometry=False)
    return {"cell_size_m": cell_size, "cell_count": len(grid["cells"]),
            "boundary_area_m2": grid["boundary_area_m2"],
            "grid_build_seconds": round(time.perf_counter() - start, 6)}


def benchmark(name, bounds):
    probe = measure_grid(bounds, 1000)
    area_km2 = probe["boundary_area_m2"] / 1e6
    old = measure_grid(bounds, resolution(area_km2, 180))
    new = measure_grid(bounds, resolution(area_km2, target_screening_cells(area_km2)))
    if not math.isclose(old["boundary_area_m2"], new["boundary_area_m2"], rel_tol=1e-8):
        raise RuntimeError("Grid area conservation failed")
    return {"name": name, "area_km2": round(area_km2, 3), "legacy": old,
            "consolidated": new,
            "cell_count_reduction_pct": round(100 * (1 - new["cell_count"] / old["cell_count"]), 2),
            "note": "Grid-cell reduction only; not measured terrain work, RF accuracy or speedup"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    results = [benchmark(name, bounds) for name, bounds in AREAS.items()]
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for result in results:
            print(f"{result['name']}: {result['area_km2']} km2 | "
                  f"legacy {result['legacy']['cell_size_m']}m/{result['legacy']['cell_count']} cells | "
                  f"new {result['consolidated']['cell_size_m']}m/{result['consolidated']['cell_count']} cells | "
                  f"{result['cell_count_reduction_pct']}% fewer cells")
        print("CAUTION: grid construction and cell count only; real DEM/RF benchmark still required.")
    return results


if __name__ == "__main__":
    main()
