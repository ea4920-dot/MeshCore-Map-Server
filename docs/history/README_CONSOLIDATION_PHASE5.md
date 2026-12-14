# Phase 5 — Conservative legacy cleanup and runtime dependency guard

This phase deliberately removes **only code/assets proven unnecessary for the current Docker runtime**. It does **not** delete historic APIs, research tools or their tests simply because their stage names are old.

## Changes

- Delete root `index.html`, an obsolete standalone webpage not referenced by Flask (`render_template('index.html')` uses `templates/index.html`).
- Stop copying `stage_c3_pool_assessment.py` into the Docker image. This module is used by historical Python tests, but not reached from the production `app` import graph. The source and its tests remain intact.
- Exclude source-only tests, docs, old standalone page, and developer-only benchmarks from the Docker build context. Retain `benchmark_c3l.py` because `stage_c3_pipeline.py` imports it at runtime.
- Add `scripts/audit_runtime_dependencies.py --check` to detect when a production Python import is missing from the Dockerfile, or a non-runtime root Python module is copied unnecessarily. Add tests for this boundary.

## Limitations

- This is a static AST import audit, not a complete proof of runtime or external API reachability. Dynamic imports and optional runtime paths require separate manual review.
- `benchmark_c27.py` is covered by tests and `benchmark_c3o.py` is documented as a CLI tool, so both are retained in source. `c3r1_ui_contracts.py` is still used by regression tests. Stage B endpoints remain registered; no public routes are removed.
- `stage_c3_pipeline.py` has an optional `with_backhaul=True` path that imports `benchmark_c3h2`, which is not in this archive. The live C3 endpoint passes `with_backhaul=False`; leave this for an explicit compatibility decision rather than silently removing it.
- No RF algorithms, API responses, SQLite schema, WarDriver ingestion, front-end CSS/JS or production configuration are modified.

## Validate in Codespaces

```sh
python3 scripts/audit_runtime_dependencies.py --check
python3 -m pytest -q tests/test_consolidation_phase5.py --tb=short
TEST_DATA=$(mktemp -d)
DATA_DIR="$TEST_DATA" python3 -m pytest -q --ignore=browser_tests --tb=short
git diff --check
```

Before publication, run the existing browser suite against a populated staging dataset, verify Docker startup and measure RF workloads. Phase 5 does not substitute for Phase 6.
