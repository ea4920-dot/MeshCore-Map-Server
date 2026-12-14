# Stage D4 — C3 planner reception-context annotations (development)

**Source baseline:** Stage D-RC2, commit `24615ea`. This patch is **not** a published image or production deployment.

## Purpose

Expose conservative nearby receiver-reception context alongside each existing C3 recommendation. **No ranking, candidate selection, RF scoring, height choice, backhaul or database schema changes.** D3 map-centre RF predictions are not used as evidence that a candidate repeater is active.

## Data flow

- The C3 planner computes recommendations using the unchanged pipeline.
- Once ranking is final, D4 reads at most **5,000** observation rows inside the planning boundary using the existing bounded read-only loader (which may return a partial spatial/time sample).
- For each of up to five recommendations, only `kind=packet` observations with valid GPS accuracy and timestamp are counted if **receiver distance + GPS accuracy <= 1,000 metres**.
- Receptions in the last **180 days** are counted separately from historical packets.
- Distinct nonblank D1 survey IDs are counted once even when split into multiple upload segments. Legacy sessions never count as independent D1 surveys.
- `repeated_recent_reception` requires at least **3 recent packets and 2 distinct D1 survey IDs**. It is a descriptive evidence-quality label, not a verification or a probability.
- If evidence cannot be read, the recommendation remains available with an explicit `unavailable` annotation. An incomplete scan never establishes absence.

## Safety and limitations

Nearby reception does **not** establish that a proposed site heard those packets, that a repeater is currently active, that the site has backhaul, or that RF modelling is correct. An empty cell is **unknown**, not a dead zone. The query only covers the requested planning bounds; packets outside are excluded even when near a boundary candidate.

No raw packet data, raw GPS observation coordinates, session IDs or survey identifiers are returned in the new annotations. The API returns only aggregate counts, a descriptive label, scan status and fixed caveats. The D1/D2/D3 endpoints and their existing semantics are unchanged.

## Validation

Run with a writable disposable `DATA_DIR`:

```bash
DATA_DIR="$D4_TEST_DATA" python3 -m pytest -q \
  tests/test_d4_planner_evidence.py \
  tests/test_d4_planner_endpoint.py \
  tests/test_d4_planner_ui_contract.py \
  --tb=short

DATA_DIR="$D4_TEST_DATA" python3 -m pytest -q --ignore=browser_tests --tb=short
```

For browser validation, start the local server and set `C3P_BASE_URL` to its URL, then run `browser_tests/test_d4_planner_context.py` alongside the existing C3, D2 and D3 browser suites.

No automatic commit, push, Docker publication or deployment is performed.
