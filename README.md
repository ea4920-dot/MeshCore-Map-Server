# MeshCore Map Server

Self-hosted reception mapping, terrain-aware RF coverage analysis and network-aware repeater planning for MeshCore.

**Release candidate:** `network-aware-crc-v0.4.0-rc2` (production validation pending). Existing production: `network-aware-crc-v0.3.2`.

## Features

- Map measured WarDriver GPS, RSSI and SNR observations; filter sessions and likely last-hop repeaters.
- Location Lab: inspect reception evidence and candidate locations.
- Site Assessment: compare antenna heights, modelled coverage, overlap and potential backhaul.
- Repeater Planner: rank candidate sites using network evidence and terrain-aware RF screening.
- Local SQLite storage and local elevation data; no remote elevation service required for modelling.

## Self-hosting with Dockge or Docker Compose

Docker Engine and Docker Compose on 64-bit Linux (AMD64 or ARM64). The tested development resource target is two CPU equivalents and 1 GiB RAM, with no additional swap. The published image is `ghcr.io/ea4920-dot/meshcore-map-server`; no source checkout is needed to run it.

1. In Dockge, create a stack (for example `meshcore-map`) and paste [`compose.yaml`](compose.yaml). Without Dockge, copy `compose.yaml` into an empty directory.
2. In the stack's `.env` (Dockge's environment editor), set the values from [`.env.example`](.env.example). `UPLOAD_TOKEN` is required: generate one with `openssl rand -hex 32` and keep it private. Set `ALLOWED_ORIGIN` to the trusted WarDriver web origin if it differs from the default. CORS is not authentication.
3. Deploy (or run `docker compose pull && docker compose up -d`). Check the container is healthy and `curl http://localhost:8086/health` returns `{"status":"ok"}`.
4. Open `http://<server>:8086`, expand **Terrain administration** at the bottom of the page, and upload an elevation GeoTIFF with the upload token (see [Terrain](#terrain)). The page reports when the terrain is active and the native engine is ready.
5. Import repeater contacts and upload a small completed WarDriver survey, then check the reception map.

The stack keeps all state (database, original and prepared terrain) in the `meshmap_data` named volume. Port 8086 is published on all interfaces: restrict it to trusted clients with a firewall, and put an HTTPS reverse proxy with access control in front for remote use. A browser WarDriver served over HTTPS cannot upload to a plain-HTTP server. Survey locations can be sensitive.

To build the image from a source checkout instead of pulling it: `docker compose -f compose.yaml -f compose.build.yaml up -d --build`.

## Terrain

The native CRC-Covlib engine needs terrain covering the complete paths you want to model. Obtain a legally usable single-band elevation GeoTIFF with CRS and NoData metadata. UK users can obtain [OS Terrain 50](https://osdatahub.os.uk/data/downloads/open/Terrain50); retain the applicable Open Government Licence attribution. Keep terrain files outside Git.

Upload it on the website (**Terrain administration**) or through the authenticated API:

```sh
curl --fail-with-body -X POST http://localhost:8086/api/terrain/upload \
  -H "Authorization: Bearer $UPLOAD_TOKEN" \
  -H 'Content-Type: application/octet-stream' --data-binary @original.tif
```

The upload is validated and staged (HTTP 202). The server then activates it automatically: no container restart is needed. It stops its workers for a moment, converts the DEM into a new, immutable terrain generation (EPSG:4326, 0.000225-degree spacing, nearest-neighbour, at most 100 million pixels), switches to it atomically, and starts again on the native engine. The previous generation is kept. If preparation fails, the previous terrain stays active and the rejected upload is kept as `terrain-pending/failed-uploaded-terrain.tif` in the data volume. Preparation failures never stop the container: without usable terrain, the server runs with RF assessment disabled until terrain is uploaded.

`GET /api/terrain/activation` reports the activation state, any error, and the RF engine in use (`rf_engine.native_crc_covlib` is `true` once native CRC-Covlib is serving requests). `/api/terrain/status` describes the active original DEM; `/health` alone does not prove RF terrain readiness. Missing terrain remains unknown, never zero elevation.

For a manual setup without automatic management (`RF_CRC_AUTO_PREPARE=0`), prepare a directory from a source checkout using Python 3.12 with Rasterio (`python3 scripts/prepare_crc_variants.py dem-data terrain wgs25-nearest`), mount it, and point `RF_CRC_TERRAIN_DIR` at it.

### Optional ITU digital maps

The MeshCore P.1812 configuration uses fixed DN=40 and N0=320, so the ITU digital maps are not required, and they are not distributed with this project. If you have obtained them under the ITU terms, place `DN50.TXT`, `N050.TXT`, `T_Annual.TXT` and `surfwv_50_fixed.txt` in an `itu-maps` directory beside the compose file, then uncomment `RF_CRC_ITU_MAP_DIR` and the `./itu-maps` volume in `compose.yaml`. An incomplete map set makes the native engine fail at startup rather than run silently without it.

## WarDriver and repeater directory

Use the existing WarDriver upload configuration with your server URL and matching upload token. The upload endpoint is `/api/sessions`. Import discovered contacts JSON using:

```sh
curl --fail-with-body -X POST http://localhost:8086/api/repeaters/import \
  -H "Authorization: Bearer $UPLOAD_TOKEN" \
  -H 'Content-Type: application/json' --data-binary @meshcore_discovered_contacts.json
```

Only repeater contacts are retained by the import. Re-importing replaces the directory, not survey recordings. Cross-project integration and reciprocal repository links are deferred to a later release.

## RF modelling and limitations

The native profile uses CRC-Covlib ITU-R P.1812-7 terrain-only propagation, 50% time/location, assumed DN=40 and N0=320, and a configurable reliability reserve (default 10 dB). The current UK planning scenario uses 869.618 MHz; check actual radio settings and local regulations. Native points-grid is preferred for sparse repeater planning; native fast areas for coverage assessments. Geometric LOS and Fresnel diagnostics are separate from RF margin and may be intentionally unassessed. Missing terrain, incomplete work and unknown evidence are not failed coverage. Predicted coverage and likely last-hop attribution are not verified connectivity or delivery probability. Calibration depends on sufficient evidence. ITU digital maps are optional and not distributed (see above). Do not assume clutter, interference or real antenna performance are represented.

## Configuration

| Variable | Purpose |
|---|---|
| `UPLOAD_TOKEN` | Required upload secret |
| `ALLOWED_ORIGIN` | Trusted browser origin |
| `DATA_DIR` | Persistent data directory (`/data`) |
| `DEM_DATA_DIR` | Original terrain (`/data/dem`) |
| `RF_PROFILE` | `native`, `legacy` or `custom` |
| `RF_CRC_TERRAIN_DIR` | Prepared terrain (`/data/dem-crc`; managed generations take precedence) |
| `RF_CRC_AUTO_PREPARE` | `1` (default in Compose): prepare and activate uploaded terrain automatically |
| `RF_CRC_ITU_MAP_DIR` | Optional ITU digital maps directory |
| `RF_CRC_MIN_MARGIN_DB` | Reliability reserve (10 dB default) |
| `RF_CRC_TERRAIN_STEP_M` | Native sampling interval (50 m default) |
| `MAX_UPLOAD_BYTES` | Survey upload limit |
| `MAX_DEM_UPLOAD_BYTES` | DEM upload limit |
| `MESHCORE_IMAGE_TAG` | Compose only: image tag to run |
| `MESHCORE_PORT` | Compose only: host port (8086 default) |

Explicit RF variables override profile defaults. Remove conflicting overrides when switching profiles. Keep `cpus: 2`, `mem_limit: 1g`, `memswap_limit: 1g` for the tested resource policy.

## Maintenance and rollback

Back up the persistent data volume consistently with the application stopped, or use SQLite's backup API for the database. Preserve the token, original and prepared terrain and previous image tag. Never delete the data volume as part of an update. Test new images in a separate stack first. To roll back, set `MESHCORE_IMAGE_TAG` to the previous tag and redeploy; restore the consistent backup if required. See [release candidate instructions](docs/RELEASE-CANDIDATE.md). Development history and older API notes are retained in `docs/development-history-pre-v040.md` by the release preparation script.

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
continues to expose the existing Flask routes and validation imports. The
Compose configuration defaults to the native CRC profile with automatic terrain
management (`scripts/activate_crc_terrain.py`, driven by `scripts/start_server.sh`).
Uploaded terrain becomes an immutable generation under `/data/terrain-generations`.
To explicitly use the legacy profile for comparison, set both `RF_PROFILE=legacy`
and `RF_CRC_AUTO_PREPARE=0` in the stack's `.env`.

The legacy bridge, strict screening, Rasterio and Rust remain available until
real-terrain native planner and site-assessment comparisons and ARM64 resource
checks establish which components can be retired. The synthetic smoke test alone
is not sufficient evidence for deleting these paths.
