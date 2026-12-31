# kingnode map

Part of [kingnode.uk](https://kingnode.uk). Formerly *MeshCore Map Server*.

## Map display

- kingnode.uk look: lower-case kingnode name and contour-ring mark (same artwork as kingnode.uk), `#0b0c12` background, purple–pink–orange gradient for primary buttons, `#c084fc` accent. The planner's green (clear / modelled pass) and red (blocked) keep their meaning.
- Reception dots: one dot per measured GPS/RSSI sample. Zoomed out, samples closer than about 4 screen pixels merge into one dot (mean RSSI). Dots do **not** predict unsurveyed coverage. (The former Heatmap / Both layers were removed.)
- Heard repeaters are labelled with the shortest unique public-key prefix (1–3 bytes, e.g. `D2`, `4A69`). Below zoom 12, nearby repeaters group into a numbered circle; tap it to zoom in.
- Coverage confidence can use 1 km, 500 m or 250 m squares. Each check stays within the same 200-square budget, so smaller squares cover a smaller area (10, 6 or 3 km across).

Self-hosted reception mapping, terrain-aware RF coverage analysis and network-aware repeater planning for MeshCore.

The number beside the name on the page is the image version that is running, set when the image is built. See the [changelog](CHANGELOG.md).

## Features

- Map measured WarDriver GPS, RSSI and SNR observations; filter sessions and likely last-hop repeaters.
- Location Lab: inspect reception evidence and candidate locations.
- Site Assessment: compare antenna heights, modelled coverage, overlap and potential backhaul.
- Repeater Planner: rank candidate sites using network evidence and terrain-aware RF screening.
- Local SQLite storage and local elevation data; no remote elevation service required for modelling.

## Self-hosting quick start

Docker Engine and Docker Compose on 64-bit Linux. The `v0.9.0` image supports AMD64 (Intel/AMD) and ARM64. Later images may be AMD64 only, because ARM64 is now an option when running *Publish Docker Image*; on ARM64, check the image tag supports it or build from source. The tested development resource target is two CPU equivalents and 1 GiB RAM, with no additional swap. Native Intel and Orange Pi hardware validation is pending.

1. Copy `compose.release-candidate.yaml` into a new stack directory as `compose.yaml` (or paste into Dockge). It uses the published `v0.9.0` image. Keep any existing production stack separate.
2. Create a private `.env` containing `UPLOAD_TOKEN=<strong random secret>`; generate a secret with `openssl rand -hex 32`. Restrict file permissions. Set `ALLOWED_ORIGIN` to the actual trusted WarDriver web origin if different from the example. CORS is not authentication.
3. The compose file keeps all data, including terrain, in one named volume, so no separate terrain mount is needed. Port 8086 must be available. Restrict access to trusted clients; use HTTPS and access controls for remote use. Survey locations can be sensitive.
4. Run `docker compose pull` and `docker compose up -d` (or Deploy in Dockge). Check `docker compose ps` and `curl http://localhost:8086/health`. Open the same address in a browser on the host, or use your configured trusted network address.
5. Upload terrain as below, restart the container, and import repeater contacts. Upload a small completed WarDriver survey and verify the reception map.

## Terrain setup

With the supplied compose file (`RF_CRC_AUTO_PREPARE=1`), upload an original GeoTIFF and restart the container: it prepares and activates the terrain at startup. RF assessments stay unavailable until then. Obtain a legally usable single-band elevation GeoTIFF with CRS and NoData metadata, covering the complete intended paths. UK users can obtain [OS Terrain 50](https://osdatahub.os.uk/data/downloads/open/Terrain50); retain the applicable Open Government Licence attribution. Keep terrain files outside Git.

Upload it through *Terrain administration* on the website, or with the authenticated API:

```sh
curl --fail-with-body -X POST http://localhost:8086/api/terrain/upload \
  -H "Authorization: Bearer $UPLOAD_TOKEN" \
  -H 'Content-Type: application/octet-stream' --data-binary @original.tif
```

Set the shell token privately first. Then restart the container (`docker compose restart`). Each upload replaces the previous one. Missing terrain must remain unknown, not zero elevation. See `/api/terrain/activation` for activation state and `/api/terrain/status` for original terrain status; `/health` alone does not prove RF terrain readiness.

### Preparing terrain manually (optional)

Only needed if you run without `RF_CRC_AUTO_PREPARE`. In that case, mount the prepared directory read-only and point `RF_CRC_TERRAIN_DIR` at it. From a source checkout, using Python 3.12 in a virtual environment with Rasterio installed:

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install rasterio==1.4.4
python3 scripts/prepare_crc_variants.py dem-data terrain wgs25-nearest
```

`dem-data` contains original `.tif` files; `terrain` must not already exist. The converter uses EPSG:4326, 0.000225-degree spacing, nearest-neighbour resampling and a 100-million-pixel safety cap. This is angular spacing, not uniform 25 m resolution. The prepared directory must be readable by container UID 10001. The native engine uses 50 m path sampling by default.

Place multiple original tiles in the original DEM directory (`DEM_DATA_DIR`). Keep original and prepared datasets consistent, and stop the server before replacing prepared files.

## WarDriver and repeater directory

The repeater directory keeps itself up to date. Every minute it takes the repeaters kingnode's radio has heard in the last 7 days, and every 6 hours the whole UK list from the MeshCore map. Where both list a repeater, the name and position heard on the air win. `/api/repeaters/sync-status` shows when each last worked.

`/api/repeaters/directory` returns the whole list and a `cursor`. `/api/repeaters/directory?since=<cursor>` returns only what changed after it.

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
| `LIVE_REPEATER_URL` | Where to read repeaters heard live (kingnode by default). Set it to nothing to turn this off |
| `DATA_DIR` | Persistent data directory (`/data`) |
| `DEM_DATA_DIR` | Original terrain (`/data/dem`) |
| `RF_PROFILE` | `native`, `legacy` or `custom` |
| `RF_CRC_AUTO_PREPARE` | `1` prepares uploaded terrain at startup |
| `RF_CRC_TERRAIN_DIR` | Prepared terrain (`/data/dem-crc` in the supplied compose file) |
| `RF_CRC_MIN_MARGIN_DB` | Reliability reserve (10 dB default) |
| `RF_CRC_TERRAIN_STEP_M` | Native sampling interval (50 m default) |
| `MAX_UPLOAD_BYTES` | Survey upload limit |
| `MAX_DEM_UPLOAD_BYTES` | DEM upload limit |

Explicit RF variables override profile defaults. Remove conflicting overrides when switching profiles. Keep `cpus: 2`, `mem_limit: 1g`, `memswap_limit: 1g` for the tested resource policy.

## Maintenance and rollback

Back up the persistent data volume consistently with the application stopped, or use SQLite's backup API for the database. Preserve the token, original and prepared terrain and previous image tag. Never delete the data volume as part of an update. Test new images in a separate stack first. To roll back production, restore the previous image and environment; restore the consistent backup if required. Development history and older API notes are retained in `docs/development-history-pre-v040.md` by the release preparation script.

## Acknowledgements and licensing

Special thanks to the Communications Research Centre Canada (CRC) and the developers and contributors of [CRC-Covlib](https://github.com/ic-crc/crc-covlib) for making their radio propagation research and software available. MeshCore Map Server integrates CRC-Covlib for ITU-R P.1812 modelling. This is an independent project; no endorsement is implied.

CRC-Covlib is MIT-licensed except for components identified in its third-party licence file. See [licence](vendor/crc-full/LICENSE.txt), [third-party licences](vendor/crc-full/LICENSE-3RD-PARTY.txt), [notices](vendor/crc-full/NOTICE.txt) and [integration provenance](CRC-COVLIB.md). These licences apply to the respective upstream components, not automatically to the entire Map Server. Thanks also to the [MeshCore](https://github.com/meshcore-dev/MeshCore) community and contributors. Terrain and map data retain their own attribution and licensing requirements.
