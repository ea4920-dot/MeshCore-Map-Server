# Phase 3 — C3 backend service separation

This is a **behaviour-preserving structural refactor** of the C3 planner HTTP adapter.

- `stage_c3_planner_validation.py`: pure, fixed UK radio-preset request validation. The original endpoint `_validate` name remains as a wrapper for compatibility.
- `stage_c3_planner_response.py`: public report metadata and optional D4 reception annotations. A failed D4 context scan remains unknown and cannot alter ranking.
- `stage_c3_planner_endpoint.py`: retains Flask route, dependency injection, request bounds, process-local busy lock and HTTP error mapping. **The lock is not cross-worker; this phase does not solve that.**
- `Dockerfile`: explicitly includes the Phase 1/2 modules and both Phase 3 modules. Without this change, the image could fail to import despite local tests passing.
- `tests/test_c3_backend_consolidation.py`: tests response preservation, fallback behaviour and Docker module wiring.

No RF formula, grid resolution, terrain budget, data schema, endpoint path or client JavaScript changes. Phase 2's coarser screening still requires a real-terrain benchmark. No obsolete modules are removed in this phase; the broader codebase cleanup follows after runtime dependency verification.

## Validation

Run from Codespaces:

```bash
DATA_DIR="$(mktemp -d)" python3 -m pytest -q tests/test_c3_backend_consolidation.py tests/test_c3p_planner_endpoint.py tests/test_d4_planner_endpoint.py --tb=short
DATA_DIR="$(mktemp -d)" python3 -m pytest -q --ignore=browser_tests --tb=short
git diff --check
```

The package is not a deployable image. After tests pass, commit the files on `feature/codebase-consolidation`. Keep the live Dockge image unchanged.
