# Phase 4 — Tactical Workbench frontend extraction

- Moves the complete CSS into `static/css/tactical-workbench.css`.
- Moves the three existing classic scripts into `static/js/reception-map.js`,
  `static/js/repeater-planner.js`, `static/js/tactical-inspector.js`.
- Preserves JavaScript execution order, existing IDs, handlers, and viewport layout.
- Adds `COPY static ./static` to Dockerfile.
- Updates source-level contracts to read HTML and actual asset contents via
  `frontend_contract_source.combined_source()`. The helper is test-only, not a runtime bundler.
- Adds six asset integrity tests and two browser smoke tests. No new JS bundler or npm build required.

## Install

`python3 apply.py --project /path/to/repository --check`
`python3 apply.py --project /path/to/repository`

## Validate

`python3 -m pytest -q tests/test_frontend_asset_split.py tests/test_coverage_crossover_ui.py tests/test_c3r1_active_ui_contracts.py --tb=short`
`DATA_DIR=$(mktemp -d) python3 -m pytest -q --ignore=browser_tests --tb=short`
`git diff --check`

Run Playwright against a server with usable data before committing or deploying.
The current release and Dockge environment are not changed by this package.
