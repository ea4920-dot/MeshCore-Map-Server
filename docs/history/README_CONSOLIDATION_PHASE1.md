# Codebase consolidation — Phase 1 (safe foundation)

This is **not** the complete codebase refactor. It makes the public C3 planner's
existing resource policy explicit, adds read-only response diagnostics, and
requires the full non-browser Python regression to pass **before** GitHub
Actions publishes a Docker image.

## What changes

- New `stage_c3_planner_policy.py`: exact existing web limits (120,000 per option;
  2,000,000 total; 30 seconds; individual assessments capped at 10 seconds).
- `stage_c3_planner_endpoint.py` reads that policy and adds `resource_policy`
  to successful JSON responses. RF ranking, budgets, algorithms and DB are unchanged.
- Docker publish workflow now gates publication on Python 3.12 regression tests.
- Two new pure-Python tests for policy.

## Installation in Codespaces

1. Ensure `feature/codebase-consolidation` is checked out and no tracked edits
   need preserving.
2. Unzip this package to `/tmp/meshcore-phase1`.
3. Run `python3 /tmp/meshcore-phase1/apply.py --project "$PWD" --check`.
4. Run `python3 /tmp/meshcore-phase1/apply.py --project "$PWD"`.
5. Run `python3 -m pytest -q --ignore=browser_tests --tb=short` with an isolated
   `DATA_DIR`, and `git diff --check`.

No Docker build, push or deployment is performed by the installer.

## Next work

Benchmark RF grid generation and per-option terrain evaluation, then perform
an isolated algorithmic optimisation with baseline-vs-candidate numerical
comparison. Do not raise live budgets or remove legacy endpoints prematurely.
