# Stage D2-dev.1 — Passive repeater evidence (backend only)

Based on the committed Map Server D1 branch (`72bac35`). This development
package does **not** expose a new API, add a Confirm Location button, change
SQLite, or modify the deployed C3-R1 planner. It adds a read-only assessment
module, an optional local audit command and synthetic regression tests.

## Policy

- A repeater becomes **eligible for manual location confirmation** only when
  the *final hop* of a supported flood route uniquely matches its full
  directory public key prefix in **at least two distinct D1 `survey_id`s**.
- Multiple upload segments with the same `survey_id` count once, even with
  thousands of packets.
- Ambiguous routing hashes, direct/unsupported routes and missing or invalid
  packets are not attributed to a repeater.
- Historical sessions without D1 `survey_id` **and** `segment_index` do not
  qualify. They remain available to the existing C3-R1 evidence engine.
- Packet timestamps must be within the last 180 days (and no more than one
  day in the future). This is an initial policy, not an RF calibration.
- Hash matches, even if repeated, are **not authenticated transmitter IDs**.
  Eligible is not location verified, active verified, or backhaul verified.
- The module reads only; it does not transmit RF, ping nodes, or write data.

## Scaling and completeness

- The scanner reads up to **250,000 packet rows** by default, newest first,
  rather than rejecting a dataset after 10,000 observations.
- If the limit is reached, the response is explicitly `partial`. Positive
  two-survey evidence is a lower bound; a repeater not yet qualifying is
  **undetermined**, not proven unheard. Unseen repeaters are represented in
  aggregate counts, not a false-negative list.
- The scan is bounded in returned rows but can still be CPU/SQLite intensive.
  Run it locally against a read-only database first. Future UI integration
  should use caching, pagination and background work if necessary.

## Local tests

```bash
python3 -m pytest -q tests/test_d2_repeater_evidence.py --tb=short
DATA_DIR="$PWD/data" python3 -m pytest -q --ignore=browser_tests --tb=short
```

## Read-only evidence audit

```bash
python3 scripts/d2_evidence_audit.py --db data/wardriver.sqlite
```

This prints only aggregate counts; no GPS positions or repeater public keys.
Your earlier local database contained zero observations, so it may show zero
eligible repeaters even though the deployed server has reception data.

## Next steps (not in this patch)

1. Test with a **copy** of real D1-uploaded data and check performance.
2. Decide how to display eligibility and evidence without overstating identity.
3. Implement confirmed coordinates/height as separate fields and preserve
   published directory locations across sync, with a reversible correction.
4. Protect write operations using the existing upload token; no accounts needed.
5. Run complete browser and Docker regression before any deployment.

## D2-dev.2 follow-up

A missing `survey_id` column now produces a clear migration-on-copy error in
read-only audits. For the optional authenticated location-confirmation panel,
see `README_D2_LOCATION_CONFIRMATION.md`.
