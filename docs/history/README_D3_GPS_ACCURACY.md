# D3-dev.3 — Real GPS accuracy retrieval

Baseline: `f555c08` with D3-dev.1 and D3-dev.2 applied, not committed.

This patch changes only `stage_c3_current_evidence.py` and adds regression tests.
The bounded C3 observation loader now returns the real SQLite `observations.accuracy`
under the D3-compatible key `gps_accuracy_m`. Both complete and sampled queries
retain the original D1 `survey_id` join and all existing C3 fields. Old fixture
schemas without an `accuracy` column produce `gps_accuracy_m=None`, not a guessed
accuracy. Existing stored `0` accuracy is passed through and rejected by the
D3 spatial engine as invalid, not treated as zero-metre precision.

No SQLite migration, upload contract, RF ranking, website or Dockerfile change.
D3 still is not connected to the public website or a production endpoint.
This patch does not prove the WarDriver uploads `accuracy_m` on every packet;
that should be checked with a real-device sample later.

## Run locally

```bash
python3 -m pytest -q tests/test_d3_coverage_confidence.py tests/test_d3_spatial_evidence.py tests/test_d3_gps_accuracy_integration.py tests/test_c3r1_current_evidence.py tests/test_d1_survey_ingestion.py --tb=short
DATA_DIR="$D3_TEST_DATA" python3 -m pytest -q --ignore=browser_tests --tb=short
git diff --check
```

Use an isolated DATA_DIR for the full suite. Do not commit or deploy yet.
