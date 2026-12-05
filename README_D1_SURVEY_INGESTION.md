# D1 server survey ingestion — development patch 2

**Base:** MeshCore Map Server C3-R1 commit `1cdfffd`. **Target branch:** `feature/d1-survey-ingestion`. **Not deployed.**

## Purpose

WarDriver v0.7.9.0-dev.2 stores a single survey ID locally across upload rotations but does **not** yet send it. This server patch adds an **optional** D1 upload extension and changes the C3 current-evidence heuristic to group uploaded segments from the same survey. **No changes to the RF terrain calculations, planner UI, repeater directory, or deployed C3-R1 image.**

## Optional upload fields

The existing `POST /api/sessions` request (`session_id`, `source`, `packets`, `track`) is unchanged. A future coordinated WarDriver patch can additionally send:

```json
{
  "session_id": "receiver_20261205T190000_segment2",
  "source": "WarDriver-v0.7.8.1",
  "survey_id": "receiver_20261205T190000",
  "segment_index": 1,
  "antenna_gain_dbi": 3,
  "packets": [],
  "track": []
}
```

`survey_id` is the session ID of segment zero; `segment_index` is zero-based. The actual WarDriver IDs should be used, not the example above. Survey ID and segment index must be supplied together; antenna gain is optional and is **nominal self-reported equipment metadata**, not measured RF performance. Uploads may arrive out of order. Duplicate `session_id` returns the original `already_exists` response; reusing a `(survey_id, segment_index)` pair with a different session returns HTTP 409.

## Database migration

`app.init()` adds nullable `survey_id TEXT`, `segment_index INTEGER`, `antenna_gain_dbi REAL` columns to the existing `sessions` table, then creates a unique partial index. It is designed to be idempotent. Existing sessions and observations are retained, with NULL D1 metadata. **Use only an isolated test database first. Back up the Dockge production volume before any future deployment.**

## Evidence semantics

The C3 current-evidence loader joins observations to sessions when D1 columns exist. Rotated segments with the same `survey_id` count as **one** survey and contribute one median. The minimum 3-packet/2-identity heuristic is preserved. Legacy rows lacking survey metadata continue to use session IDs for **C3-R1 compatibility**, but that fallback is explicitly flagged in `current_evidence.independence_warning` and is **not proof of independent surveys**. Future D2 location-confirmation eligibility must require explicit independent D1 surveys; it must not use the legacy fallback. Packet reception does not prove repeater connectivity or verified location.

## Testing

From the Map Server repo on `feature/d1-survey-ingestion`:

```bash
D1_TEST_DATA=$(mktemp -d "$HOME/Downloads/meshcore-d1-test-data.XXXXXX")
cp -R data/. "$D1_TEST_DATA/"
DATA_DIR="$D1_TEST_DATA" python3 -m pytest -q tests/test_d1_survey_ingestion.py tests/test_c3r1_current_evidence.py tests/test_c3r1_oversized_integration.py --tb=short
DATA_DIR="$D1_TEST_DATA" python3 -m pytest -q --ignore=browser_tests --tb=short
git diff --check
```

Test first with an isolated database and an isolated Docker container. Do **not** use the live production volume for development tests. The WarDriver remains on its original upload format until its separate coordinated patch is ready.

## Known limitations

- This is a **server-only** patch; no real WarDriver D1 survey metadata will arrive yet.
- Historical sessions cannot reliably be grouped into original field surveys.
- Browser UI and Map Server public planner are not modified.
- No new MeshCore RF transmissions or repeater verification are introduced.
- The local test environment used to prepare this patch lacks Flask and Rasterio; full server regression tests must run in the project's configured Python environment before committing or deploying.

## D1-dev.2: Unicode and metadata-only backfill

Survey IDs now accept printable Unicode receiver names (up to 120 characters)
while rejecting control/format characters and surrounding whitespace. This
matches WarDriver's existing session naming more closely. Session IDs remain
unchanged and all database writes use bound SQL parameters.

**Backfill is optional.** If a segment was uploaded to C3-R1 before the
server understood D1 metadata, a repeat `POST /api/sessions` will still return
`already_exists` without altering it. To attach existing locally recorded D1
metadata, an authenticated client can instead send:

```http
POST /api/sessions/metadata
Authorization: Bearer <UPLOAD_TOKEN>
Content-Type: application/json
```

```json
{"session_id":"segment-existing", "survey_id":"original-first-segment-id", "segment_index":1, "antenna_gain_dbi":3}
```

The endpoint returns `metadata_updated` or `already_exists` (HTTP 200),
`404` for an unknown session, `409` for conflicting assignments, and `400`
for invalid fields. It never inserts, replaces or deletes packet observations,
and cannot create a missing session. Metadata is associated with an upload
session by its existing exact `session_id`; it is not inferred from timestamps.
Only holders of the existing upload token can call this endpoint. This does
not prove independent field surveys or authenticate a repeater.

**Important:** WarDriver D1-dev.3 does not automatically call this new endpoint.
Backfill automation, if needed, must be separately implemented and tested.
Do not send production tokens or actual survey coordinates to GitHub.
