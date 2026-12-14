# Stage D2-dev.3 — Map-based user-confirmed repeater locations (development only)

## Purpose

This update builds on D2-dev.1 and D1 survey-aware ingestion. It adds an
optional heard-repeater confirmation panel to the Reception Map, an authenticated
API and a separate SQLite table for physical positions and estimated antenna
heights. No transmissions, repeater enquiries, pings or new accounts.

## Eligibility and caveats

- A repeater needs **two distinct recent D1 survey IDs** with a unique likely
  last-hop routing-hash match. Rotated upload segments count once.
- An ambiguous route hash, a legacy upload without survey metadata, or an
  unsupported route never establishes eligibility.
- The 180-day evidence window and 250,000-row bounded scan are provisional.
  A partial scan never proves absence. A positive match is a lower bound.
- The evidence is **not authenticated direct RF reception** and does not
  establish that a repeater is currently online or connected bidirectionally.
- The physical location is user-reported. Estimated antenna heights are not
  measured. A confirmation is not RF verification.
- An empty eligible list is expected until new D1 recordings are uploaded.

## UI

Open **Map → Repeater locations**. The **Heard repeaters** checkbox controls
markers for repeaters associated with packet evidence. Directory-only repeaters
are not shown in this layer. The map continues to display historical heard
repeaters, but does not mistake them for eligible D1 surveys.

Tap a heard marker to see likely packet counts and open its location details.
Enter the existing upload token and choose **Check evidence eligibility**;
the scan is **on demand** and is never performed automatically. Markers are
then styled for heard/unknown, observed but not eligible, eligible, or
location-confirmed. When eligible, select **Place on map**, click the known
physical position, review coordinates and estimated height range, then save.
Coordinates can also be entered manually. Correcting or withdrawing a
confirmation uses the same panel. The token is not saved in browser storage.

After an authenticated scan, confirmed positions can be displayed in the
current browser session. Public/unauthenticated map data still uses the
published directory position. The current RF engine does not use confirmed
coordinates or heights.

The existing Map Server upload token is still required for evidence inspection
and writes. No new user accounts are introduced. A partial scan cannot prove
absence of evidence. An eligible status remains a provisional hash-based
attribution, not direct radio verification.

## API

All routes require `Authorization: Bearer <UPLOAD_TOKEN>` and do not store
credentials in browser storage:

- `POST /api/d2/location-candidates` with `{}`: authenticated on-demand evidence
  summary and matched/confirmed repeater records.
- `POST /api/d2/locations/confirm`: `{ "public_key": "<64 lowercase hex>",
  "lat": 51.5, "lon": -1.7, "height_min_m": 5, "height_max_m": 8 }`.
  The server **rechecks eligibility** and rejects ineligible repeaters.
- `POST /api/d2/locations/withdraw`: `{ "public_key": "<64 lowercase hex>" }`.

The location table is created idempotently on application initialisation.
Directory sync and directory import do not overwrite confirmations. The
confirmed position and height range are **not yet used in terrain, backhaul,
planner rankings, or public directory responses**. This is deliberate: the
RF integration is a separate, later review and test gate.

## Test locally

```bash
python3 -m pytest -q tests/test_d2_location_confirmation.py tests/test_d2_repeater_evidence.py --tb=short
DATA_DIR="$D2_TEST_DATA" python3 -m pytest -q --ignore=browser_tests --tb=short
```

Use a **copy** of any real SQLite database for tests. Do not run development
patches against the production Dockge volume. The legacy-schema audit now
explains that D1 migration must be run on a database copy rather than raising
an opaque SQLite missing-column traceback.

## Deployment status

Not committed, published or deployed as part of this package. Real-device
Bluetooth validation remains a separate WarDriver release gate. Keep the
existing C3-R1 production image unchanged.

## D2-dev.4 RF integration (development)

The selected-site `/api/lab/c3/backhaul` route uses **published directory positions**
by default. An authenticated request with the existing upload token may use
user-confirmed positions and model both ends of each confirmed antenna-height
range. This preserves private confirmed coordinates in the public/anonymous
backhaul response. The website reuses the transient token typed in the Map's
Repeater locations panel; it does not store the token.

The base `screened_path_count` remains the lower-height calculation for backward
compatibility. `robust_height_range_path_count` requires both endpoint RF screens
to pass. Missing upper results remain unknown, not failed or verified. Terrain
and Fresnel are recomputed at both bounds, and results label whether a path uses
published or user-confirmed coordinates. A passing lower and upper bound does
**not** establish all intermediate heights, a real-world link, or current repeater
activity. Planner site rankings are unchanged.
