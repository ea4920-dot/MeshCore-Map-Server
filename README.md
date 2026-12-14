# MeshCore Map Server

Self-hosted reception mapping, terrain-aware RF coverage analysis and network-aware repeater planning for MeshCore.

**Release candidate:** `network-aware-crc-v0.4.0-rc1` (publication and production validation pending). Existing production: `network-aware-crc-v0.3.2`.

## Features

- Map measured WarDriver GPS, RSSI and SNR observations; filter sessions and likely last-hop repeaters.
- Location Lab: inspect reception evidence and candidate locations.
- Site Assessment: compare antenna heights, modelled coverage, overlap and potential backhaul.
- Repeater Planner: rank candidate sites using network evidence and terrain-aware RF screening.
- Local SQLite storage and local elevation data; no remote elevation service required for modelling.

## Self-hosting quick start

Docker Engine and Docker Compose on 64-bit Linux (AMD64 or ARM64). The tested development resource target is two CPU equivalents and 1 GiB RAM, with no additional swap. Native Intel and Orange Pi hardware validation is pending.

1. Obtain the published release candidate image after CI succeeds. Copy `compose.release-candidate.yaml` into a new stack directory as `compose.yaml` (or paste into Dockge). Keep the existing production stack separate.
2. Create a private `.env` containing `UPLOAD_TOKEN=<strong random secret>`; generate a secret with `openssl rand -hex 32`. Restrict file permissions. Set `ALLOWED_ORIGIN` to the actual trusted WarDriver web origin if different from the example. CORS is not authentication.
3. Prepare terrain as below before starting the native profile. The compose file uses `./terrain:/terrain:ro` and a separate named data volume. Port 8086 must be available. Restrict access to trusted clients; use HTTPS and access controls for remote use. Survey locations can be sensitive.
4. Run `docker compose pull` and `docker compose up -d` (or Deploy in Dockge). Check `docker compose ps` and `curl http://localhost:8086/health`. Open the same address in a browser on the host, or use your configured trusted network address.
5. Upload original terrain and import repeater contacts. Upload a small completed WarDriver survey and verify the reception map.

## Terrain setup

Native CRC currently needs a prepared WGS84 GeoTIFF directory as well as original DEM data for elevation and geometric diagnostics. Automatic preparation is not yet implemented. Obtain a legally usable single-band elevation GeoTIFF with CRS and NoData metadata, covering the complete intended paths. UK users can obtain [OS Terrain 50](https://osdatahub.os.uk/data/downloads/open/Terrain50); retain the applicable Open Government Licence attribution. Keep terrain files outside Git.

From a source checkout, using Python 3.12 in a virtual environment with Rasterio installed:

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install rasterio==1.4.4
python3 scripts/prepare_crc_variants.py dem-data terrain wgs25-nearest
```

`dem-data` contains original `.tif` files; `terrain` must not already exist. The converter uses EPSG:4326, 0.000225-degree spacing, nearest-neighbour resampling and a 100-million-pixel safety cap. This is angular spacing, not uniform 25 m resolution. Copy the prepared directory beside the Compose file, readable by container UID 10001. The native engine uses 50 m path sampling by default.

Upload an original DEM via the website or authenticated API (the upload replaces the fixed uploaded terrain filename):

```sh
curl --fail-with-body -X POST http://localhost:8086/api/terrain/upload \
  -H "Authorization: Bearer $UPLOAD_TOKEN" \
  -H 'Content-Type: application/octet-stream' --data-binary @original.tif
```

Set the shell token privately first. For multiple original tiles, use an appropriately prepared original DEM directory. Keep original and prepared datasets consistent; stop the test stack before replacing prepared files. Missing terrain must remain unknown, not zero elevation. See `/api/terrain/status` for original terrain status; `/health` alone does not prove RF terrain readiness.

## WarDriver and repeater directory

Use the existing WarDriver upload configuration with your server URL and matching upload token. The upload endpoint is `/api/sessions`. Import discovered contacts JSON using:

```sh
curl --fail-with-body -X POST http://localhost:8086/api/repeaters/import \
  -H "Authorization: Bearer $UPLOAD_TOKEN" \
  -H 'Content-Type: application/json' --data-binary @meshcore_discovered_contacts.json
```

Only repeater contacts are retained by the import. Re-importing replaces the directory, not survey recordings. Cross-project integration and reciprocal repository links are deferred to a later release.

## RF modelling and limitations

The native profile uses CRC-Covlib ITU-R P.1812-7 terrain-only propagation, 50% time/location, assumed DN=40 and N0=320, and a configurable reliability reserve (default 10 dB). The current UK planning scenario uses 869.618 MHz; check actual radio settings and local regulations. Native points-grid is preferred for sparse repeater planning; native fast areas for coverage assessments. Geometric LOS and Fresnel diagnostics are separate from RF margin and may be intentionally unassessed. Missing terrain, incomplete work and unknown evidence are not failed coverage. Predicted coverage and likely last-hop attribution are not verified connectivity or delivery probability. Calibration depends on sufficient evidence. The ITU digital map warning is expected in the current package; proprietary datasets are not distributed. Do not assume clutter, interference or real antenna performance are represented.

## Configuration

| Variable | Purpose |
|---|---|
| `UPLOAD_TOKEN` | Required upload secret |
| `ALLOWED_ORIGIN` | Trusted browser origin |
| `DATA_DIR` | Persistent data directory (`/data`) |
| `DEM_DATA_DIR` | Original terrain (`/data/dem`) |
| `RF_PROFILE` | `native`, `legacy` or `custom` |
| `RF_CRC_TERRAIN_DIR` | Prepared terrain (`/terrain`) |
| `RF_CRC_MIN_MARGIN_DB` | Reliability reserve (10 dB default) |
| `RF_CRC_TERRAIN_STEP_M` | Native sampling interval (50 m default) |
| `MAX_UPLOAD_BYTES` | Survey upload limit |
| `MAX_DEM_UPLOAD_BYTES` | DEM upload limit |

Explicit RF variables override profile defaults. Remove conflicting overrides when switching profiles. Keep `cpus: 2`, `mem_limit: 1g`, `memswap_limit: 1g` for the tested resource policy.

## Maintenance and rollback

Back up the persistent data volume consistently with the application stopped, or use SQLite's backup API for the database. Preserve the token, original and prepared terrain and previous image tag. Never delete the data volume as part of an update. Test new images in a separate stack first. To roll back production, restore the previous image and environment; restore the consistent backup if required. See [release candidate instructions](docs/RELEASE-CANDIDATE.md). Development history and older API notes are retained in `docs/development-history-pre-v040.md` by the release preparation script.

## Acknowledgements and licensing

Special thanks to the Communications Research Centre Canada (CRC) and the developers and contributors of [CRC-Covlib](https://github.com/ic-crc/crc-covlib) for making their radio propagation research and software available. MeshCore Map Server integrates CRC-Covlib for ITU-R P.1812 modelling. This is an independent project; no endorsement is implied.

CRC-Covlib is MIT-licensed except for components identified in its third-party licence file. See [licence](vendor/crc-full/LICENSE.txt), [third-party licences](vendor/crc-full/LICENSE-3RD-PARTY.txt), [notices](vendor/crc-full/NOTICE.txt) and [integration provenance](docs/CRC-COVLIB.md). These licences apply to the respective upstream components, not automatically to the entire Map Server. Thanks also to the [MeshCore](https://github.com/meshcore-dev/MeshCore) community and contributors. Terrain and map data retain their own attribution and licensing requirements.

## Repository navigation

- `docs/`: release instructions, CRC provenance and historical development notes (`docs/history/`).
- `tools/benchmarks/`: historical standalone benchmarks; run from the repository root using `python3 -m tools.benchmarks.<module>`.
- `tools/validation/`: standalone synthetic validation tools.
- `tests/helpers/`: frontend regression helpers.
- `scripts/`: existing operational and build scripts (unchanged).
- `app.py`: Flask/Gunicorn entry point and API wiring.

### Planning package

`planning/` contains antenna gain comparison, candidate selection, optimisation and planning policies. Historical benchmark overlay scripts now default to `meshcore-map-server:consolidation03-$arch`; build the current Dockerfile for the target architecture before running them.

### Runtime layout

`app.py` remains the Flask/Gunicorn entry point. `planning/` contains site selection and planning services; `rf/` contains propagation, terrain and coverage; `network/` contains directory and network evidence; `wardriving/` contains packet decoding and reception analysis. The legacy and native RF modes are retained. Rebuild benchmark images after relocating packages.

Manual Site Assessment orchestration lives in `planning/site_assessment.py`; the Flask route remains in `app.py` and passes its dependencies explicitly.

### Consolidated backend

Coverage request validation lives in `planning/assessment_validation.py`; `app.py`
continues to expose the existing Flask routes and validation imports. The local
Compose configuration defaults to the native CRC profile with automatic terrain
preparation. Original DEMs remain in `/data/dem`; prepared data is managed under
`/data/dem-crc` or the active terrain generation. To explicitly use the legacy
profile for comparison, set both `RF_PROFILE=legacy` and `RF_CRC_AUTO_PREPARE=0`
in the Compose environment file. Existing deployed stacks are not modified.

The legacy bridge, strict screening, Rasterio and Rust remain available until
real-terrain native planner and site-assessment comparisons and ARM64 resource
checks establish which components can be retired. The synthetic smoke test alone
is not sufficient evidence for deleting these paths.
