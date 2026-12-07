# Consolidation Phase 2 — Bounded wide-area C3 screening

This is a targeted **performance / resolution trade-off** in the *preliminary C3 site-ranking* path, not a terrain-engine rewrite. It does not affect D1–D4 evidence ingestion, the coverage-crossover API, backhaul, or selected-site 1 km RF inspection.

## Change

- Areas at or below **180 km²** retain the previous resolution policy (target 180 cells, 1 km where feasible).
- Larger areas target **72 preliminary cells** rather than 180, rounding the grid resolution up to whole kilometres. Edge clipping can produce more than 72 cells. The existing 1,000-cell cap and grid validation remain in force.
- The response now reports `screening_grid_policy`, `screening_grid_target_cells`, and `screening_grid_cell_count` alongside `screening_cell_size_m`.
- No RF pass/fail/unknown semantics, terrain evaluator, per-option work cap, overall work cap, deadlines, or candidate ranking logic were changed.

## Why

The supplied failed request used 2 km screening and consumed 1,999,999 / 2,000,000 terrain work units without a completed option. The supplied successful request used 1 km screening, completed 30 options and consumed 1,146,340 units. Wide-area assessment cost rises with evaluated cell count. Coarser preliminary screening can reduce that work while keeping site-specific inspection fine-grained.

## Important limitation

**RF numerical predictions at larger areas WILL change because the sampling grid is coarser.** They are not directly comparable to the previous resolution, and no improvement in physical accuracy is claimed. A smaller grid does not guarantee completion: complex terrain or time limits may still stop the run. All partial results remain incomplete, never treated as coverage passes or failures.

The included test simulates a fixed per-cell terrain-work cost; it proves a bounded reduction in evaluation count and an option completing under that synthetic budget. It is **not** a real DEM benchmark. Compare real work units, time, completed options and recommended sites on staging with the same area, DEM and data before production promotion.

## Validation in Codespaces

```bash
TEST_DATA=$(mktemp -d)
DATA_DIR="$TEST_DATA" python3 -m pytest -q --ignore=browser_tests --tb=short

git diff --check
```

Do not deploy to the live Dockge server until browser checks and staging tests with a copy of the real terrain and repeater database pass. Leave `COVERAGE_TERRAIN_WORK_UNITS=80000` on the current live service.
