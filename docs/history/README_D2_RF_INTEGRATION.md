# D2-dev.4 — Confirmed repeater RF integration (development)

This patch applies to Map Server commit `7cf582b` on `feature/d1-survey-ingestion`.

- Anonymous C3 backhaul requests continue using **published** directory positions and the global assumed repeater height.
- Requests with the existing upload token use user-confirmed coordinates and model the lower and upper estimated antenna-height bounds for selected paths.
- Both passes use the existing bounded terrain, Fresnel and RF engine. An upper-bound path not assessed due to limits remains unknown.
- The lower-bound `screened_path_count` is preserved for existing clients. `robust_height_range_path_count` counts confirmed paths whose lower and upper screens both pass.
- Confirmed coordinates are returned **only** to callers presenting the upload token; the unauthenticated response does not reveal them.
- The browser reuses the token entered in the Reception Map's Repeater locations panel (in memory only). Without that token, planner backhaul remains based on published positions.
- The C3 site ranking, coverage model, and published repeater directory are unchanged.
- A user-confirmed location and a theoretical terrain/RF pass do not verify a working radio link or current repeater activity.

## Local validation

```bash
DATA_DIR="$D2_TEST_DATA" python3 -m pytest -q tests/test_d2_rf_integration.py tests/test_c3r1_backhaul_heights.py tests/test_c3r1_backhaul_sampling.py tests/test_c3p_backhaul_restoration.py --tb=short
DATA_DIR="$D2_TEST_DATA" python3 -m pytest -q --ignore=browser_tests --tb=short
```

Use a copied SQLite database. Do not deploy before the full Python and Playwright suites pass, and verify the public endpoint does not expose user-confirmed coordinates.
