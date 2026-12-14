# Rust Hybrid — Stage 2 (opt-in native LOS kernel)

This stage introduces a PyO3 Rust implementation of the **post-sampling** LOS
and Fresnel numerical loop, preserving the Python reference path by default.

It does **not** parallelise the full planner yet. The previous real profile
showed that Rasterio sampling and sample-fraction construction, not this
numerical loop, dominate execution. Stage 3 will address bounded two-core
scheduling after a validated native baseline.

## Mac installation

From the repository root in the existing Python virtual environment:

```sh
python3 -m maturin develop --release -m rust/meshcore_rf_native/Cargo.toml
python3 -m pytest -q tests/test_rust_rf_stage2.py --tb=short
python3 -m pytest -q --ignore=browser_tests --tb=short
```

The native module is optional. The default `RF_NUMERIC_ENGINE=python` keeps the
original Python LOS implementation. To test the Rust path on a local server or
in the same tests:

```sh
RF_NUMERIC_ENGINE=rust python3 -m pytest -q tests/test_terrain_data.py tests/test_coverage_screening.py --tb=short
```

`RF_NUMERIC_ENGINE=auto` uses Rust if the extension is installed and otherwise
falls back to Python. `RF_NUMERIC_ENGINE=rust` fails explicitly if unavailable.

## Stage 2 safety boundaries

- DEM sampling, coordinate transforms, NoData, budget charges and candidate
  ranking remain in Python.
- Rust accepts only validated, finite numeric arrays, checks an elapsed-time
  deadline and releases the Python GIL while calculating.
- The Python implementation remains the default and reference implementation.
- There are no Dockerfile changes in Stage 2; Stage 4 will add multi-platform
  native builds and local Docker testing.
- Exact floating-point bitwise agreement is not promised across compilers;
  classification agreement and tight numerical tolerances are required.

Do not deploy Stage 2 to production until the complete two-core hybrid passes
end-to-end equivalence, performance, and Docker memory-limit validation.
