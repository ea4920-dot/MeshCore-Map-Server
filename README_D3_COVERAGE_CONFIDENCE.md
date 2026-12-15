# Stage D3.1 — Coverage classification foundation (development)

Baseline: `f555c08` (`stage-d-rc1`). This is a **backend-only, opt-in** classification module; no API, database schema, Dockerfile, map UI, or RF ranking has been changed.

`stage_d3_coverage_confidence.classify_coverage_cells(model_cells, observations_by_cell, scan_completeness=...)` combines existing coverage-assessment cell states (`pass`, `fail`, `unassessed`) with **already spatially assigned** received packet observations. Its outputs are descriptive and JSON serializable:

- `observed_and_modelled`: packet reception at the receiver position and a modelled RF pass.
- `observed_only`: packet reception, but no modelled pass (including unassessed cells).
- `modelled_only`: modelled RF pass without qualifying packets in the supplied data.
- `insufficient_evidence`: neither a modelled pass nor a qualifying received packet.

A packet is counted only when it has `kind='packet'`, valid latitude/longitude and a parseable timestamp. Track-only points are **not** RF receptions. No packet is never a negative coverage observation. A modelled fail does not establish RF absence. Observed does not mean continuously available, currently verified, attributable to a particular repeater, or confirmed from independent surveys.

## Scope boundary

This function deliberately does **not** map packet GPS positions to model cell polygons: the model grid and C3 survey grid must not be assumed identical. D3.2 will implement an explicit, tested spatial join and account for survey independence, GPS quality, timestamps, and incomplete scans. D3.3 will expose the classifications in the UI. Do not use this module to change site ranking or display confidence percentages.

## Tests

```bash
python3 -m pytest -q tests/test_d3_coverage_confidence.py
DATA_DIR="$PWD/data" python3 -m pytest -q --ignore=browser_tests --tb=short
```

Use an isolated `DATA_DIR` for the full suite, as in the prior release testing. Do not commit, deploy or publish this development package until local tests pass.

## D3.2 — Spatial evidence and survey quality (development)

D3.2 adds `stage_d3_spatial_evidence.assess_spatial_coverage(...)`. It is an **opt-in, read-only backend helper**. No Flask route, Dockerfile, SQLite schema, website overlay, C3 site ranking or production release has changed.

The helper requires:

- The **exact** result of `coverage_grid.generate_coverage_grid(boundary, cell_size_m)`; it verifies that the supplied boundary reconstructs the grid.
- The RF assessment's model cells, one per grid cell, with tuple `cell_id` values and `proposed_local_state` (`pass`, `fail`, `unassessed`).
- GPS-positioned observations (`kind`, `lat`, `lon`, timezone-aware `ts`, and `gps_accuracy_m` in metres). Optional `survey_id` identifies D1 surveys; `session_id` alone does not count as independent evidence.
- The original boundary used to generate the grid. This is **not** the separate C3 reception-evidence heuristic grid.

Example (with already available `grid`, `rf_cells`, `observations`, and `boundary`):

```python
from stage_d3_spatial_evidence import assess_spatial_coverage

report = assess_spatial_coverage(
    grid, rf_cells, observations, boundary=boundary,
    scan_completeness='partial',
)
```

For a packet to be attributed to one cell, its GPS uncertainty radius must fit entirely inside the **projected square cell and the clipped survey boundary**. The algorithm uses the original survey boundary rather than artificial clipped-triangle seams. Missing GPS accuracy, invalid or future timestamps, track points, outside-boundary points and boundary-crossing uncertainty are counted in diagnostics but **not** treated as failed RF reception. A row cap of 100,000 and a grid cap of 10,000 fail closed rather than silently return partial results. If input was sampled, pass `scan_completeness='partial'`.

Each cell retains D3.1's four descriptive categories and adds `recent_packet_count`, `historical_packet_count`, `recent_distinct_d1_surveys`, `recent_legacy_packet_count`, and `evidence_quality`. The labels distinguish repeated recent reception (at least three packets from at least two D1 survey IDs in the last 180 days), limited recent evidence, legacy-only evidence, historical-only evidence and no spatially qualified packets. These are **not percentages, confidence probabilities, authenticated survey independence, proof of a direct repeater link or proof of continuous coverage**. A modelled pass remains theoretical. Output does not include packet contents, coordinates or survey identifiers.

**Integration dependency:** The current `stage_c3_current_evidence.load_bounded_observations` database query does not expose a GPS accuracy field. D3.2 therefore cannot safely classify existing database rows by location until we explicitly verify and, if necessary, extend WarDriver upload metadata and Map Server ingestion/storage. We must not invent a default GPS accuracy to make old observations appear verified. D3.3 will address this data contract before exposing any new map layer.

Run locally:

```bash
python3 -m pytest -q tests/test_d3_coverage_confidence.py tests/test_d3_spatial_evidence.py
```

## D3-dev.4 — Reception Map confidence overlay (development)

The opt-in `POST /api/d3/coverage-confidence` endpoint takes the same validated
hypothetical RF assessment settings as `/api/lab/coverage-assessment`, with
additional fixed limits: 1 km cells, no selected active repeater scenario,
maximum 200 cells and 400 RF path evaluations. The endpoint calculates a new
bounded model for the specified proposed site and joins up to 10,000 bounded
SQLite observation rows to its **exact** RF grid. A capped sample is explicitly
labelled `partial`; a model interrupted by computational limits is also labelled
`partial`. No raw packet payloads, GPS points or survey identifiers are returned.

The Reception Map's **Coverage confidence** control assesses a hypothetical
repeater at the **current map centre** in a 10 km by 10 km box, using 3 dBi
antenna assumptions, a user-selectable 1–30 m model height and the existing
869.618 MHz radio model. Zoom to at least level 10, open the control and select
**Assess map centre**. The overlay is separate from the normal reception dots,
reception dots, heard repeater markers and C3 Repeater Planner. Its cells can be
hidden or cleared without changing existing map layers or C3 ranking.

The four colour categories distinguish observed reception, theoretical model
passes, their intersection and insufficient evidence. They are **not verified
coverage, confidence probabilities or proof of no reception**. A selected cell
shows aggregate GPS-qualified packet counts, historical/recent observations,
number of distinct D1 survey IDs and model state. Missing GPS accuracy is
never fabricated; older packets may appear as historical observations.

The server uses the same terrain computation budget and time limit as the
existing assessment service. A modelled pass is conditional on the hypothetical
site and radio assumptions. The endpoint is read-only with respect to
observations and sessions; no RF transmissions are initiated.

Local verification (set a writable test database directory first):

```bash
DATA_DIR="$D3_TEST_DATA" python3 -m pytest -q \
  tests/test_d3_map_endpoint.py tests/test_d3_map_ui_contract.py \
  tests/test_d3_coverage_confidence.py tests/test_d3_spatial_evidence.py
DATA_DIR="$D3_TEST_DATA" python3 -m pytest -q --ignore=browser_tests --tb=short
```

Browser verification: run the app locally, then execute
`C3P_BASE_URL=http://127.0.0.1:8097 python3 -m pytest -q browser_tests/test_d3_map_confidence.py`.
Do not publish this development patch until full Python and browser regression
suites pass.
