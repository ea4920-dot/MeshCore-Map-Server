# MeshCore RF hybrid overhaul — Stage 1 of 4

**Baseline:** `a725eb1` (`feature/coverage-evidence-filters`).

This stage changes only terrain elevation acquisition. No Rust compiler is needed yet.

## What changes

- Retains Rasterio/GDAL for GeoTIFF reads and CRS transformation.
- Replaces per-cell `dataset.sample()` with request-scoped, 128x128 decoded
  raster windows for genuine Rasterio dataset readers.
- Caps decoded window tiles at **16 MiB per assessment budget** (in addition
  to the existing bounded elevation-cell cache and GDAL's own cache).
- Preserves first-covering-finite elevation selection, NoData, cell positions,
  RF maths, deadlines, work-unit charging and candidate ordering.
- Falls back to per-point sampling for other dataset implementations or
  window-read errors.
- Provides immediate rollback via `RF_TERRAIN_SAMPLER=legacy`.
- Updates the explicit Docker module copy list.

This is not a full terrain-data memory cap; GDAL, Python, database and other
requests also consume memory. Stage 4 validates the complete container under
2 CPUs and 1 GiB RAM.

## Installation on Mac (VS Code terminal)

1. Create a branch from the committed baseline:

   ```sh
   git switch feature/coverage-evidence-filters
   git switch -c feature/rust-rf-engine
   ```

2. Extract the ZIP in `~/Downloads` and run from the repository root:

   ```sh
   python3 ~/Downloads/meshcore-rust-stage1/apply.py --project "$PWD" --check
   python3 ~/Downloads/meshcore-rust-stage1/apply.py --project "$PWD"
   ```

3. Run targeted and full tests:

   ```sh
   python3 -m pytest -q tests/test_terrain_window_sampler_core.py tests/test_terrain_window_sampler.py tests/test_terrain_data.py tests/test_coverage_screening.py --tb=short
   python3 -m pytest -q --ignore=browser_tests --tb=short
   python3 scripts/audit_runtime_dependencies.py --check
   git diff --check
   ```

4. Benchmark the synthetic terrain sampler:

   ```sh
   python3 scripts/benchmark_terrain_sampler.py
   ```

5. Repeat your **same** full C3 profiler request on the same local data and
   bounds, then compare with the 14.4454-second prior baseline. The previous
   profile was collected with cProfile, which adds overhead; compare with the
   same profiler and settings, not just an unprofiled stopwatch run.

6. To compare or temporarily roll back just the sampler, set
   `RF_TERRAIN_SAMPLER=legacy` before launching the local server or profiler.
   This option changes neither the Docker CPU quota nor the RF work budget.

7. Only commit after full tests and output comparisons pass:

   ```sh
   git add -- Dockerfile repeater_planner.py terrain_window_sampler.py tests/test_terrain_window_sampler.py tests/test_terrain_window_sampler_core.py scripts/benchmark_terrain_sampler.py README_RUST_STAGE1.md
   git diff --cached --check
   git commit -m "RF: add bounded terrain window sampling with legacy fallback"
   git push -u origin feature/rust-rf-engine
   ```

**Do not deploy to Dockge in Stage 1.** Stages 2–4 will add the Rust kernels,
parallel execution and final local Docker verification. No existing SQLite or
terrain files are modified by this patch.
