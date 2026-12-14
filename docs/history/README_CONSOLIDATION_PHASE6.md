# Phase 6 — Release validation and measurement

This package is **release tooling**, not another RF algorithm change. It does not alter the Flask endpoints, RF maths, WarDriver ingestion, SQLite schema, mobile UI or Docker runtime image contents. The live service remains unchanged until deployment.

## New checks

1. `scripts/phase6_grid_benchmark.py` compares legacy (180-target) and Phase 2 (72-target) screening grids for two fixed areas. It verifies equal assessed boundary area and reports cell count and grid-construction time. **This is not a terrain/propagation benchmark.**
2. `scripts/phase6_compare_planner_reports.py --before old.json --after new.json` compares two **saved `/api/lab/plan/c3` response JSON files** from the *same request and same data snapshot*, reporting complete/incomplete/skipped options, terrain work, elapsed time, resolution and recommendations. It never asserts RF equivalence when resolution differs.
3. The Docker publishing workflow now checks JavaScript syntax and verifies `/health`, `/`, and static CSS/JS assets inside a built container before publishing a multi-architecture image.
4. `tests/test_phase6_release_validation.py` protects these validation utilities and workflow checks.

## Codespaces validation

```bash
TEST_DATA=$(mktemp -d)
DATA_DIR="$TEST_DATA" python3 -m pytest -q --ignore=browser_tests --tb=short
python3 scripts/audit_runtime_dependencies.py --check
python3 scripts/phase6_grid_benchmark.py
node --check static/js/reception-map.js
node --check static/js/repeater-planner.js
node --check static/js/tactical-inspector.js
git diff --check
```

The grid benchmark is a **cell-count** measurement, not evidence of faster RF calculations or more accurate coverage. Phase 2's coarse screening intentionally changes RF predictions on larger areas.

## Required staging checks before production

- Build/publish the branch with the existing GitHub Actions workflow. Confirm both `linux/amd64` and `linux/arm64` manifests and that its Python, Node, dependency, and container HTTP checks all pass.
- Deploy the image to a **separate Dockge staging stack** with a different port, distinct container name, and **separate persistent `/data` volume**. Never mount the production `/data` read-write into staging. Do not expose staging publicly without access controls.
- If using production data, make a consistent SQLite backup (SQLite backup API or `sqlite3 .backup`) and a separate copy of the terrain DEM. Never copy a live SQLite database file alone while it has an active WAL.
- Keep the production `COVERAGE_TERRAIN_WORK_UNITS` at its known-working value `80000` during staging. This variable does not directly override the C3 endpoint's per-option allocation.
- Confirm `/health` responds, both tabs render, mobile viewport is fitted, and no JavaScript errors occur. Run `browser_tests/test_phase4_assets.py`, `browser_tests/test_d3_map_confidence.py`, and `browser_tests/test_d4_planner_context.py` against the staging URL, where Playwright is installed.
- On **the same DEM and database snapshot**, submit the same small and wide C3 planning requests to the old and new images. Save each JSON response privately. Compare with:

```bash
python3 scripts/phase6_compare_planner_reports.py \
  --before baseline-wide.json --after consolidated-wide.json \
  --output comparison-wide.json
```

- Verify the wider-area result has an acceptable number of **complete** options, and inspect any `work_budget_exhausted` or `deadline_exhausted` diagnostics. A different grid resolution means RF coverage and rankings are not numerically interchangeable.
- In Coverage & Compare, select real directory repeaters, confirm cyan existing-only, green proposed-only, amber crossover, and distinct WarDriven evidence. Clear/reselect a candidate and verify stale layers disappear. Directory coordinates and assumed-active repeater status are not field verification.
- Confirm existing WarDriver uploads, D1–D4 evidence, database integrity, and hillshade with actual DEM data.

## Publication and rollback

After staging passes, publish the image using `workflow_dispatch` on `feature/codebase-consolidation` with tag `consolidated-v1.0-rc1`. Save the existing Dockge Compose YAML, exact running image tag/digest, and a consistent data backup **before** changing the live image line. Preserve all volumes, ports and environment variables. Update/recreate only after verifying image availability.

If the new image fails, restore the previous **actual** image tag/digest and recreate without removing volumes. If a schema or data migration occurred, image rollback alone is insufficient; restore the matching database backup. This phase does not intentionally add a schema migration.

## Release decision

A passing unit suite and a green Docker build are necessary but **not sufficient** for live deployment. The outstanding gate is real-data staging, RF comparison and browser validation. Do not report Phase 2 as an RF speedup until a matched terrain benchmark demonstrates it.
