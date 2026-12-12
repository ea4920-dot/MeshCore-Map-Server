# MeshCore Map Server v0.4.1-dev — Docker

A compatible update to the original WarDriver map server. It keeps the existing `/api/sessions` upload contract, session IDs, SQLite tables, and persistent `./data` directory.

## C3 performance release candidate — `c3-performance-v1.0`

This update accelerates the C3 area-based repeater recommendation endpoint (`POST /api/lab/plan/c3`). A bounded, request-local terrain profile cache reuses ground geometry across antenna-height assessments while retaining height-specific LOS/Fresnel evaluation and logical terrain work accounting. The optional Rust extension provides native RF calculations and affine geometry, with portable execution and optional runtime-selected AVX2 (x86-64) or NEON (ARM64). No GPU is required. Python execution remains available.

### Measured performance

The Swindon reference request uses an 11 × 11 candidate grid, 1 km screening cells, a 35 km maximum radius and five requested recommendations. Seven runs per configuration in ARM64 Linux Docker on an Apple Silicon Mac, with a two-CPU quota and 1 GiB memory limit, produced these median endpoint times:

| Configuration | Median |
| --- | ---: |
| Baseline (optimisations disabled) | 2.940 s |
| Terrain profile cache | 0.973 s |
| Cache and native Rust | 0.838 s |
| Native Rust with explicit SIMD | 0.874 s |
| SIMD and two coverage workers | 0.839 s |

The recommended native configuration was 3.51× faster (71.5% less time). Benchmark outputs were equivalent apart from elapsed-time metadata. Maximum reported process RSS across configurations was approximately 102 MiB; container peak accounting differed and is not used as a definitive peak measurement. Local regression testing reported 753 passing tests and 169 passing subtests (browser tests excluded). These are fixture-specific results, not a guarantee for other datasets, deadline-limited requests or Intel hardware. The original server request took 18.17 s; actual performance after deployment has not yet been measured.

### Recommended container settings

Merge these settings into the existing service; retain its authentication, ports, data volume and DEM configuration:

```yaml
environment:
  RF_C3_PROFILE_CACHE: "1"
  RF_NATIVE_GEOMETRY: "1"
  RF_NUMERIC_ENGINE: "rust"
  RF_GEOMETRY_SIMD: "0"
  RF_C3_WORKERS: "1"
cpus: 2.0
mem_limit: 1g
memswap_limit: 1g
```

The CPU quota limits aggregate CPU time to two CPU equivalents, not affinity to two specific physical cores. Docker `1g` is 1 GiB (1,073,741,824 bytes); the matching swap limit disallows additional swap where supported. Explicit SIMD and two coverage workers remain opt-in (`RF_GEOMETRY_SIMD=1`, `RF_C3_WORKERS=2`); neither demonstrated a compelling additional benefit on the tested Mac. The Intel Core i7-6700K supports AVX2, but container feature exposure and actual performance must be verified on that host. To disable the optimisations, set the cache, native geometry and SIMD flags to `0`, select `RF_NUMERIC_ENGINE=python`, and use one worker.

### Build, publish and upgrade

The Dockerfile builds the native extension from the locked Cargo dependencies and installs its Linux wheel into the Python 3.12 runtime. GitHub Actions **Publish Docker Image** publishes AMD64 and ARM64 images to `ghcr.io/ea4920-dot/meshcore-map-server`. After regression and image validation, run the workflow on the intended source branch with a unique image tag (proposed: `c3-performance-v1.0`). Wait for successful publication before changing Dockge. The proposed tag is not a claim that the image has already been published.

For an existing Dockge deployment, back up the persistent data volume consistently with the application stopped, retain the existing upload token and volume mappings, and update only the image tag and intended environment/resource settings. Check `/health` and repeat a representative C3 request. Do not delete the persistent volume. If needed, restore the previous image tag and previous environment settings; restore the backup if an incompatible data change prevents rollback. For the existing deployment the previous image tag is `coverage-evidence-v1.1`.

The existing RF modelling limitations, terrain budgets and cooperative deadlines still apply. Predicted coverage is not proof of connectivity. Native acceleration and caching do not change that distinction.

## Stage D4 development checkpoint (unreleased)

Stage D4 adds read-only, bounded nearby-reception annotations to existing C3 site recommendations. These explain packet counts, D1 survey identities, GPS uncertainty, age and incomplete scans **without changing C3 rankings or treating receiver observations as proof of candidate-site RF coverage**. See `README_D4_PLANNER_EVIDENCE.md`. The published Stage D-RC2 image remains unchanged.

## What's new

- Combined reception map across uploaded sessions; session selector still works.
- Heatmap / Dots / Both display. The heatmap is an aggregation of **measured** GPS/RSSI samples into map-scale cells; it does **not** predict unsurveyed coverage.
- Server-side MeshCore flood-route **likely last-hop** matching using 1-, 2-, or 3-byte routing hashes from uploaded `payload_hex`.
- Alphabetically sorted, searchable **heard-only** repeater multi-selection (up to 8), populated from uniquely attributed receptions. Each repeater has a consistent colour within the selected dataset, with opacity determined by measured RSSI. Other directory repeaters are retained for lookup, not listed as heard.
- Optional observed-overlap outlines for sampled map cells containing uniquely attributed receptions from two or more selected repeaters. These do not imply predicted coverage.
- Repeater directory is imported once by an administrator; all users see consistent names.
- Experimental **Repeater Planner** ranks candidate areas for installing new repeaters using GPS survey tracks, received packets, known repeater directory positions, and optional local terrain data.

**Protocol limitation:** MeshCore's received radio event has no authenticated immediate-transmitter ID. A unique last flood-path hash is only a *likely* previous repeater. Direct-routed packets and ambiguous matches are not assigned. An unmatched packet remains on the general reception map.

## Experimental Repeater Planner

The separate **Repeater Planner** is a passive experimental aid for selecting areas to inspect for *new* repeaters. It does not estimate where existing repeaters are located. The map can display received packet locations, GPS survey routes, weak-reception samples, surveyed cells with few or no recorded receptions, directory repeater coordinates, and ranked candidate areas. An area with no recorded packet receptions is unknown—not proof of a dead zone, a failed transmission, or a delivery failure. Packet density is a cautious proxy for observed network activity; the database does not record all transmission attempts, delivery success, or guaranteed survey duration.

Choose a planning rectangle on the map or enter its south/west/north/east bounds. Candidate antenna height, approximate existing repeater height, maximum geographic search radius, recommendation count, grid resolution, and the six score-factor weights are configurable. Weights are normalized by the API; factors unavailable without DEM data are omitted and remaining weights renormalized. Candidates are restricted to the selected rectangle. The composite score is a relative, explainable planning priority, **not** a probability of success or validated radio coverage prediction. Factors disclose surveyed weak/uncertain-area access, geographic backhaul potential, optional terrain visibility, an observed strong-reception overlap proxy, evidence quality, and relative elevation. Unique last-hop hash matches remain probabilistic route evidence and are never treated as confirmed immediate transmitter identities. Receptions are not assigned to a repeater based on proximity.

With local DEM coverage, approximate terrain line of sight is sampled between candidate sites and survey targets / known repeater coordinates, including Earth curvature and configured antenna heights. Path spacing follows the raster's CRS and affine pixel grid, with samples no farther apart than half a pixel along either grid axis. Each path is limited to 2,048 samples, and each planning or connection request shares a 100,000 raster-work-unit budget; paths that exceed either bound are unassessed rather than reported clear. The geometric path uses linear latitude/longitude interpolation and the curvature model uses the true mean Earth radius (k=1). Separate first Fresnel-zone diagnostics use `r1 = sqrt(lambda * d1 * d2 / (d1 + d2))`, with distances in metres and `lambda = c / f`. The request may supply `radio_frequency_mhz` and `fresnel_clearance_fraction`; defaults are 869 MHz (an explicit modelling assumption, not a known radio configuration) and 0.6 (an engineering screening criterion). A path is screened for the configured fraction of the first-zone radius at sampled interior points. The report distinguishes geometrically blocked paths, geometrically clear paths with insufficient clearance, sufficient clearance, and unavailable/unassessed terrain. These diagnostics do not affect geometric LOS fields or planner scores, and are not probabilities, RF link predictions, or a predicted coverage footprint. Diffraction and other propagation effects are not modelled. Without usable DEM coverage, the planner reports **Terrain unavailable** and returns preliminary geographic analysis only; incomplete path coverage or bounded candidate checks are reported as **Terrain analysis partial**, with unassessed terrain factors disclosed. No paid or remote elevation service is used. Site access, permission, power, interference, antenna performance, and physical suitability are unknown; all candidates require on-site inspection.

The planner checks its 12-second terrain deadline between sampling and raster operations; blocking GDAL calls cannot be interrupted, so this is a cooperative deadline rather than a hard wall-clock guarantee. A backhaul is terrain-clear when at least one path is clear, terrain-blocked only when every relevant path was assessed and blocked, and otherwise remains unavailable or unassessed. For the selected terrain targets, the visibility score is a conservative lower bound: visible target weight divided by all eligible selected-target weight. The assessed-weight fraction and path-reason counts disclose incomplete sampling; this score is neither a probability nor proof that unassessed paths are blocked.

### Standalone RF link-budget calculations

`rf_link_budget.py` provides free-space path loss, received power, receiver sensitivity, link margin, and asymmetric bidirectional calculations. The planner optionally exposes these as read-only diagnostics on candidate-to-repeater paths; RF results do not affect candidate scores.

Supply optional `rf_configuration` on `POST /api/lab/plan` or `POST /api/lab/connections`. It contains an explicit `frequency_mhz`, a `candidate` endpoint profile, and an `existing_repeaters` object keyed by each repeater's exact public key. Each profile contains `transmit_power_dbm`, `antenna_gain_dbi`, `system_loss_db`, and `receiver_sensitivity_dbm`. The endpoint's antenna gain and system loss are used for both transmit and receive paths; transmit power and sensitivity remain directional. Missing configuration or fields produce unavailable diagnostics, never zero-filled radio values. The intentionally broad input-validation ranges are 0.1–100,000 MHz, −100–100 dBm for power, −100–100 dBi for gain, 0–200 dB for system loss, and −250–100 dBm for sensitivity. These are input bounds, not equipment capability or regulatory limits. RF frequency is independent of the existing Fresnel `radio_frequency_mhz`; without RF configuration, Fresnel retains its existing 869 MHz modelling default.

The path-loss result is free-space spreading only. Terrain LOS and first Fresnel-zone clearance remain separate geometric diagnostics; neither is applied as an arbitrary path-loss penalty. Diffraction, clutter, fading, interference, antenna orientation, and other propagation effects are not modelled. The optional sensitivity estimator uses `-174 dBm/Hz` (thermal-noise density near 290 K), bandwidth, noise figure, and required SNR; it is not a hard-coded LoRa sensitivity. Positive margin means predicted received power exceeds supplied sensitivity, not that a packet will be delivered or that a terrain-blocked/unassessed path is viable. Zero-distance FSPL is rejected because the point-to-point expression is undefined there.

### Optional Ordnance Survey Terrain 50

The planner supports locally prepared [OS Terrain 50](https://osdatahub.os.uk/data/downloads/open/Terrain50) grids under the Open Government Licence v3.0. Terrain can be mounted locally or uploaded directly to the server's persistent data volume. Missing raster coverage remains unavailable, and any terrain line of sight is only approximate.

See [dem-data/README.md](./dem-data/README.md) for the official source/licence attribution, the exact 272 tiles currently prepared for the Swindon/Oxfordshire area, checksum, extraction/conversion command, and coverage notes. The local GeoTIFF is created outside the image with GDAL and mounted read-only at `/dem`. The bounded, read-only `GET /api/lab/terrain/hillshade.png` endpoint renders only a 256×256 transparent overlay for a valid planning rectangle.

The experimental read-only planning API is `POST /api/lab/plan`. Its JSON body contains `area` (`south`, `west`, `north`, `east`), `candidate_height_m`, `existing_height_m`, `max_radius_km`, `recommendation_count` (3–5), and odd `grid_size` (5–21). Optional Fresnel settings are `radio_frequency_mhz` (>0) and `fresnel_clearance_fraction` (0–1); omitted values use the disclosed 869 MHz modelling assumption and 0.6 engineering screening criterion. Optional `rf_configuration` adds free-space diagnostics and requires endpoint profiles for the candidate repeater and any existing repeater being analysed. The planner performs these calculations only for selected candidates and their already assessed, bounded repeater paths; the result does not affect scores. An optional `score_weights` object accepts the six named factor weights, each between 0 and 1; omitted factors use the defaults returned in the response. It reads existing observations and directory rows only; it does not modify observations, sessions, or repeaters. Work is bounded to a 10,000-row observation scan, 10,000 directory entries, 500 scoring targets, a 21×21 candidate grid, terrain line-of-sight checks at 40 candidate sites, 36 terrain targets, 16 DEM files, and a 12-second calculation budget. Elevation is sampled at candidate grid points separately; terrain paths outside the 40-site LOS cap remain explicitly unassessed. Excessive input returns a clear error. Existing `/health`, upload, session, repeater import, and coverage APIs remain unchanged.

Connectivity evidence is opt-in with `"include_connectivity": true`; the default request does not scan additional packet rows or add response fields. When enabled, the planner reads at most the latest 10,000 packet observations and builds one bounded inferred route-evidence graph per request. A repeater summary is returned only for directory repeaters considered as candidate backhaul; it reports exact-key route-hash evidence, inferred directed neighbours (up to 10 per direction), evidence-observation and distinct-session counts, and inferred-component membership. Ambiguous and unknown hops are left unresolved, never bridged or assigned by proximity. Scan caps and incomplete analyses are disclosed. These are route-hash inferences, not authenticated or verified radio links or proof that a directory repeater is active; duplicate observations are not counted as independent transmissions. Raw packet payloads and observation identifiers are not returned, and connectivity diagnostics do not affect candidate scores.

### Upload terrain from a terminal

`POST /api/terrain/upload` accepts a single-band GeoTIFF as binary `application/octet-stream` and requires the same `UPLOAD_TOKEN` using `Authorization: Bearer …` as the existing upload APIs. Uploads are streamed, validated, and atomically installed as the fixed filename `uploaded-terrain.tif`; the default directory is `/data/dem` inside the existing persistent `/data` volume. Set `DEM_DATA_DIR` to another **writable** DEM directory if required. The maximum upload size defaults to 250 MiB and can be changed independently with `MAX_DEM_UPLOAD_BYTES`. No filename or path is accepted from the request, and the upload cannot target the SQLite database.

```sh
curl --fail-with-body \
  -H "Authorization: Bearer $UPLOAD_TOKEN" \
  -H "Content-Type: application/octet-stream" \
  --data-binary @dem-data/os_terrain50_swindon_oxfordshire.tif \
  http://127.0.0.1:8086/api/terrain/upload

curl --fail http://127.0.0.1:8086/api/terrain/status
```

Keep the configured DEM directory writable by the application container. In particular, do not set `DEM_DATA_DIR` to a read-only mount when uploading; use `/data/dem` to install the file into the existing persistent volume. The planner and terrain status endpoint discover newly uploaded files without restarting the container. `GET /api/terrain/status` reports the installed filename and raster metadata, but never returns the configured server path or upload token.

Selecting a ranked candidate requests individual nearby repeater paths from the read-only `POST /api/lab/connections` endpoint. The JSON body contains the selected `candidate` (`lat`, `lon`), the plan `area`, `candidate_height_m`, `existing_height_m`, and `max_radius_km`; optional Fresnel and RF settings follow the planning endpoint. Candidate coordinates must lie inside the validated plan area. The endpoint considers only directory repeaters within that radius, assesses the nearest 40 at most, and has a five-second terrain calculation budget. Each returned path is labelled terrain clear, terrain blocked, unassessed, or terrain unavailable, with separate Fresnel and (when configured) bidirectional RF diagnostics; repeaters omitted by the cap are counted as unassessed. Missing DEM samples are never classified as blocked. These sampled terrain and free-space calculations are not proof of radio connectivity, and no packets or pings are sent. The planner map hides unrelated candidate-to-repeater paths while a candidate is focused; ranking and score calculations are unchanged.

## Local isolated Docker test

Build and exercise the planner separately from production using port `8086` and the dedicated named test volume. Keep any existing test volume; do not substitute a production data mount:

```sh
docker build -t meshcore-map-server:0.4.1-dev .
docker stop meshcore-location-lab
docker rm meshcore-location-lab
docker run -d --name meshcore-location-lab \
  -p 127.0.0.1:8086:8080 \
  -v meshcore-location-lab-test-data:/data \
  -e DEM_DATA_DIR=/dem \
  -v "$PWD/dem-data:/dem:ro" \
  meshcore-map-server:0.4.1-dev
curl --fail http://127.0.0.1:8086/health
curl --fail http://127.0.0.1:8086/api/coverage
```

If no local DEM directory exists, omit `DEM_DATA_DIR` and the `/dem` mount; planning remains available as clearly labelled geographic-only analysis. The named test volume is persistent and these commands do not clear it. Stop/remove replaces only the named test container, not its volume. For a fresh isolated database, use a different named volume.

## Deploy / upgrade

1. **Back up the existing `data` folder** (especially `data/wardriver.sqlite` and any SQLite WAL/SHM files) before upgrading. Stop the old container first so the backup is consistent.
2. Extract this ZIP. If upgrading, place the existing `data` directory inside the new `meshcore-map-server` folder. Do not delete or overwrite the existing database.
3. Copy `.env.example` to `.env`, set a strong `UPLOAD_TOKEN` (the same token the WarDriver users will enter), and keep `.env` private. For an upgrade, copy your old `.env` instead.
4. Run `docker compose up -d --build` from the folder containing `compose.yaml`.
5. Check `docker compose ps`, then `curl http://localhost:8080/health` (on the Docker host). Expected response: `{"status":"ok"}`.
6. Open `http://localhost:8080/` on the host, or access it through your existing HTTPS reverse proxy / Cloudflare Tunnel. The Compose file binds only to `127.0.0.1` by default.
7. Import a MeshCore **discovered contacts JSON** file using the authenticated endpoint below. Only type-2 repeaters are kept. Re-importing replaces the server's directory, **not** the recordings.

### Import the repeater directory

On the Docker host, from the directory containing the exported JSON:

```sh
curl -X POST 'http://localhost:8080/api/repeaters/import' \
  -H "Authorization: Bearer YOUR_UPLOAD_TOKEN" \
  -H 'Content-Type: application/json' \
  --data-binary @meshcore_discovered_contacts.json
```

Expected response: `{"status":"saved","repeaters":1234}` (count varies).

If the exported JSON is only on a phone, transfer it securely to the server administrator. Do not upload the token or directory to a public GitHub repository.

### Using the map

- **All sessions** combines recorded reception dots across uploads.
- **Heard repeaters** shows only repeaters uniquely matched as *likely last-hop* in the selected dataset. Search names or public-key prefixes, then select up to eight. Click a selected chip to remove it or Clear to return to all receptions.
- **Heatmap** displays averaged RSSI near measured points; **Dots** displays each received packet; **Both** overlays both.
- When one or more repeaters are selected, the map shows only their uniquely attributed receptions; unknown and ambiguous packets are excluded. General reception view includes them. RSSI controls opacity within each repeater colour; the optional overlap outline marks sampled cells with at least two selected repeater identities.
- Colour assignment is deterministic for a given heard-repeater list, but can change when the directory or session filter changes. The displayed legend/chips are authoritative.
- Overlap depends on map zoom/grid size and survey density. It is not proof of continuous coverage. All selected repeater signals are measured at the receiving WarDriver node.
- An empty heard list means either no directory is imported or no uploaded packet has a uniquely matching flood last-hop hash.

## Compatibility and safety

- WarDriver v0.7.5 can continue uploading unchanged: the server uses the existing `payload_hex`, GPS, RSSI, and SNR fields. The upload URL remains `/api/sessions`.
- Existing `/health`, `/api/sessions`, and `/api/observations` routes remain.
- New `/api/coverage` is read-only and public, like the map. The directory import and session upload require the token.
- `/api/coverage/v2` is an optional read-only analysis endpoint. Its compact response reports observation ID/time, GPS, RSSI/SNR, route-hash candidate counts, attribution summaries, and bounded geographic statistics. It does not change `/api/coverage` for valid MeshCore packet recordings.
- V2 accepts `session`, `repeater_key` (full lowercase 64-character key), `limit` (1–5000; default 1000), `after_id` (exclusive ascending row-id cursor), `cell_size_m`, `required_snr_db`, and `diagnostic=1`. Session and packet-kind filters apply in SQLite before the scan limit. The limit counts scanned packet rows, not matches for a selected repeater; repeater matching is done immediately after each packet is decoded, so a page can contain fewer receptions than its scan limit. `after_id` advances past the last scanned row, preventing pagination gaps or repeats. Scan results include `scanned`, `capped`, and `next_after_id`.
- `cells` and `all_packet_statistics.cells` always describe all scanned packet receptions with valid GPS/RSSI, regardless of `repeater_key`. `selected_repeater_evidence.final_hop.cells` and `.intermediate_hop.cells` contain only packets whose route hashes are compatible with the selected repeater. Those are candidate-reception measurements, not confirmed repeater coverage. Repeater filtering applies to `receptions`, `attribution`, and `selected_repeater_evidence`; it does not narrow all-packet statistics.
- Intermediate-hop unique and ambiguous attribution counts are non-exclusive packet counts: one packet can contain multiple selected-compatible hops of different match statuses. Each packet contributes at most once to a given stage's geographical cells.
- The default response reports every hop's hash, width, full candidate count, and unique/ambiguous/unknown status without returning candidate public keys. Distances are calculated only for the selected repeater when its key is compatible with a hop. `diagnostic=1` opts into candidate-key lists, with a maximum scan limit of 100 observations and a total expansion cap of 10,000 identities; exceeding a bound returns an error rather than silently truncating data. Ambiguous hashes remain ambiguous regardless of distance, and a unique prefix match is still probabilistic route evidence, not authenticated transmitter identity.
- SNR margin is omitted unless a threshold is explicitly supplied. RSSI/SNR medians, linearly interpolated 10th-percentile SNR, session counts, and spherical geographic cell density are descriptive measurements, not predicted coverage. They describe the received RF packet and do not independently authenticate its transmitter. Independent-transmission counts are unavailable because stored observations have no packet-level transmission identifier.

### Coverage Analysis v2 packet-format assumptions

The decoder was checked against the upstream MeshCore [`Packet.h`](https://github.com/meshcore-dev/MeshCore/blob/main/src/Packet.h) and [`Packet.cpp`](https://github.com/meshcore-dev/MeshCore/blob/main/src/Packet.cpp) definitions and the available public WarDriver Android [`www/index.html`](https://github.com/ea4920-dot/MeshCore-WarDriver-Android/blob/main/www/index.html) source (v0.7.8.5). That receive handler removes the three-byte receive-event prefix (`bytes.slice(3)`) and formats each byte as two hex digits joined by spaces. The server stores that `payload_hex` representation; it is a complete MeshCore packet, not only route bytes. The exact v0.7.5 artifact is not present in the available source history, but the production diagnostic's 100 legacy-decoder acceptances are consistent with this byte-separated format. The server accepts at most 1,024 payload-hex text characters and now rejects longer values instead of silently truncating them. A maximum-size 254-byte packet formatted with spaces is 761 text characters.

The supported version-0 packet layout is header, optional four-byte transport codes for route types 0 and 3, encoded path-length byte, path hashes, then payload. The firmware's generic packet reader requires a non-empty payload of at most 184 bytes, a path of at most 64 bytes, and rejects width 4 as reserved. The path-length byte stores width in its top two bits and hop count in its low six bits; therefore maximum encoded hop counts are 63 (1-byte hashes), 32 (2-byte hashes), and 21 (3-byte hashes). These are protocol-derived limits, not a separate guessed maximum. Accordingly, a 15–29 hop route is valid for one-byte hashes and can be valid for two-byte hashes up to 32; a 29-hop three-byte route is not valid under the 64-byte path bound. Flood route types 0/1 can provide path evidence; direct types 2/3 are parsed but are not classified as flood repeater coverage. The final path entry is appended by the latest forwarding repeater in upstream [`Mesh.cpp`](https://github.com/meshcore-dev/MeshCore/blob/main/src/Mesh.cpp), but it still does not authenticate the immediate RF transmitter. Future header versions and payload-type-specific payload semantics are not interpreted by this analyzer.

Malformed/truncated packets and unsupported header versions are now rejected by route decoding. This is a verified correction to the parser, not a change to the SQLite data or to valid recordings. Analysis is bounded to 100,000 route-hop summaries per request; larger expansions return an explicit limit error.

### Connectivity evidence extraction

`connectivity_evidence.py` is a standalone helper for supported flood routes (types 0 and 1). It emits a directed inferred adjacency only for consecutive route hashes that each uniquely match a repeater in the supplied directory; ambiguous and unknown hops are retained and break adjacency. These are probabilistic route-hash relationships, not verified radio links. The helper does not connect the final route hash to the WarDriver receiver, and independent transmission counts remain unavailable without packet-level identifiers. Processing is bounded by observation, route-hop, repeater and candidate-reference limits.

### Connectivity evidence graph

`connectivity_graph.py` builds a sparse directed graph from the ordered route evidence above, retains observation/session/time and hop/hash provenance, and keeps unresolved adjacent hops separate from inferred edges. Counts describe deduplicated route observations, not independent transmissions; directory candidates are not proof that a repeater is active. Graph components cover inferred-edge endpoints only and are components of the inferred evidence graph, not verified network connectivity. Observed-neighbour and predicted-RF edges are not yet supplied by this module. The forwarding semantics were checked against pinned MeshCore commit [`75b04ef06def54b348400cb1b138afb6749ffd4f`](https://github.com/meshcore-dev/MeshCore/tree/75b04ef06def54b348400cb1b138afb6749ffd4f): [`Packet.h`](https://github.com/meshcore-dev/MeshCore/blob/75b04ef06def54b348400cb1b138afb6749ffd4f/src/Packet.h) defines flood route types 0/1, and [`Mesh.cpp`](https://github.com/meshcore-dev/MeshCore/blob/75b04ef06def54b348400cb1b138afb6749ffd4f/src/Mesh.cpp) appends each forwarding node's hash to the ordered path. This supports inferred route adjacency, not authenticated or confirmed RF connectivity.

### Coverage gain aggregation

`coverage_gain.py` aggregates precomputed cell areas and screening states; it does not generate geographical cells or coverage maps. `pass` and `fail` mean only that an upstream model passed or failed its screening criteria. `unknown` and `unassessed` remain distinct from failure. Additional area is counted only where the existing state is `fail` and the proposed state is `pass`; candidate passes over an unknown or unassessed baseline are reported separately as unresolved gain, and overlapping passes are counted once. These state areas are not confirmed communication outcomes or ACK/delivery probabilities. This standalone aggregator does not perform terrain, Fresnel, RF, database, or API calculations.

### Coverage assessment grid

`coverage_grid.py` generates clipped cells from a `west`/`south`/`east`/`north` bounding-area mapping or a single simple polygon ring of `(longitude, latitude)` points. It uses a boundary-centered spherical Lambert azimuthal equal-area projection (authalic Earth radius), densifies boundary edges at 0.25-degree intervals, clips in projected metres, and reports the projected boundary/grid area conservation error. Grid conservation tolerance is `max(1e-6 m², 1e-8 × boundary area)`. Cell IDs are stable `(row, column)` indices for the same boundary and projection origin. Each representative sample point carries its clipped cell area as `sample_weight_m2`; it is not an unweighted random sample. The grid is capped at 100,000 cells, with additional candidate/clip-work limits. Boundaries crossing the antimeridian, exceeding 80 degrees latitude or projection-center radius, or containing holes/self-intersections are rejected. This is a spherical-area approximation, not an ellipsoidal survey-grade area calculation. If a DEM resolution is supplied, nominal cell size must be at least that resolution; partial edge cells are conservatively flagged as potentially sub-resolution.

### Radio-path screening

`coverage_screening.py` screens one path using the existing bounded terrain/Fresnel analysis and `rf_link_budget.py`; bidirectional screening reuses one terrain pass and calculates each RF direction from its own endpoint transmit/receive profile. Supply explicit frequency, Fresnel fraction, required link-margin threshold, and `network_assumptions_available=True` to permit a `pass`. Missing radio/network assumptions produce `unknown`; missing DEM, nodata, unsupported antimeridian paths, or exhausted terrain work produce `unassessed`. An assessed LOS, Fresnel, or directional-margin failure produces `fail`; a detected failure takes precedence over unavailable criteria, while `unassessed` takes precedence over `unknown`. A pass is still conditional screening—not proof that a repeater is active or communication will succeed. Free-space calculations add no diffraction or clutter penalties.

### Geographical coverage assessment

`coverage_assessment.py` combines clipped cells from `coverage_grid.py`, per-path results from `coverage_screening.py`, and area totals from `coverage_gain.py`. Existing repeater records are screened only when their IDs are explicitly selected: `active_repeater_ids=None` means the baseline is unknown, while `[]` explicitly models no active repeaters. Selected repeaters are treated as active scenario members, but their own network connectivity is not independently verified. Candidate local footprint is reported separately from backhaul, which requires a separately passing direct candidate-to-selected-repeater path and is never inferred from historical graph edges. The defaults cap a run at 1,000 cells, 4,000 directory records, and 10,000 total path evaluations; caller limits can be lower. A reached path/deadline/terrain-work limit preserves the generated domain and marks remaining path-dependent cell results unassessed; known empty or unknown baseline scenarios retain their meaning. A grid exceeding its cell cap is rejected rather than truncated. Results remain conditional screening estimates, not confirmed coverage or ACK probabilities.

The optional read-only `POST /api/lab/coverage-assessment` endpoint accepts a geographic `boundary`, `cell_size_m`, a proposed repeater with coordinates, antenna height and optional radio profile, explicit receiver radio settings, frequency, Fresnel fraction, required link margin, and an optional screening direction. `active_repeater_ids` must be `null` for unknown activity, `[]` for an explicitly empty scenario, or a list of selected directory public keys; selected repeaters also require `existing_antenna_height_m` and may have explicit per-key `existing_radio_profiles`. `GET /api/lab/coverage-assessment/repeaters` returns only directory public keys, names, and valid coordinates for the Planner's explicit active-set selector, with a 10,000-record cap and invalid-coordinate count. The service loads terrain only from its configured local DEM directory and returns terrain availability, area totals, backhaul status, per-reason diagnostics, and computation-limit status without exposing packet observations or payloads. Requests are capped at 1,000 cells, 4,000 selected repeaters, 10,000 scanned directory records, 10,000 path evaluations, a cooperative 10-second deadline, and the existing 16-file DEM scan limit; excessive workloads are rejected or remaining work is reported as unassessed. These are conditional model-screening estimates, not confirmed coverage or ACK probabilities.

The Repeater Planner automatically assesses a selected candidate through `POST /api/lab/coverage-assessment`, using the current planning rectangle and antenna heights from Planning settings. Its documented UK planning preset is 869 MHz, 22 dBm repeater transmit power, 0.6 Fresnel clearance, 0 dB required margin, and bidirectional screening. This is an explicit modelling preset, not a claim about every UK radio. The candidate antenna gain is user-configurable; candidate and existing repeater gains are independent, and each single gain value is supplied to both transmit and receive calculations for that radio. No receiver sensitivity, system loss, survey receiver profile, or survey receiver antenna height is inferred; configure known values in **Advanced radio and network assumptions**. Blank RF fields remain unknown. User choices are persisted in browser local storage. Assessments are debounced; stale requests are aborted. Successful results are cached in page memory for up to 30 seconds (eight entries maximum), and radio/height/boundary changes clear the cache; a changed DEM status is detected on the next response and also clears it. Without an explicit active-repeater selection, the baseline remains unknown rather than empty. The result panel keeps local footprint, existing overlap, definite additional area, unresolved areas, and backhaul/network-connected gain separate. The map displays state-coloured weighted representative sample points and the assessment boundary; it does not draw clipped cell polygons. This is a sample visualization, not a geographical coverage map.

The same panel can compare two to five selected planner candidates with `POST /api/lab/coverage-assessment/compare`. Each candidate keeps its legacy planner score as context, while local footprint, overlap, definite additional area, unresolved candidate-pass area, conditional network-connected gain, backhaul, and computation completeness are reported independently. Results are ordered by candidate ID but are deliberately not ranked by modelled or unresolved area; the endpoint shares terrain data and a work budget and caps total path evaluations. Comparison renders the assessment boundary and per-site totals, not per-candidate cell layers; the single-candidate assessment remains the cell-sample map view.

Clients may also assess one candidate in the same `POST /api/lab/plan` request by adding `coverage_assessment` with `candidate` (`lat`, `lon`, optional `radio_profile`) and `settings` (the coverage-assessment fields other than `proposed_repeater`); the site must exactly match a candidate returned by that plan. The proposed antenna height comes from the planner's `candidate_height_m`. The response adds top-level `coverage_assessment` results and the selected candidate's `legacy_score`; existing planner scores and ranking are unchanged. Omitting this option preserves the legacy response shape. Missing radio or DEM inputs remain unknown/unassessed, and inferred connectivity evidence is never used as active-network or backhaul confirmation.

### Temporary historical decoder diagnostic

`GET /api/coverage/v2/decoder-diagnostics` is a temporary, authenticated, read-only diagnostic. It scans at most 100 packet observations (optionally filtered by `session`) and returns aggregate strict-versus-legacy decoder counts, failure reasons, ASCII-whitespace counts, text-length parity, and normalized byte-length buckets. It does not return packet bytes or contents, observation IDs, timestamps, session identifiers, GPS coordinates, RSSI/SNR values, or repeater identities. The legacy count reproduces the previous parser's acceptance rules for comparison only; acceptance does not prove that the bytes form a complete or protocol-valid packet.

The production results' `non_hex` and `odd_hex_length` groups are explained by the space-separated byte representation: `bytes.fromhex()` accepts ASCII whitespace between byte pairs, while the prior strict checks treated the separators as invalid characters or counted them toward odd text length. The two prior `packet_too_long` results were rejected by a text-character limit, so their normalized raw byte sizes are needed to determine whether they satisfy the 254-byte protocol boundary. The parser now normalizes only forms accepted by `bytes.fromhex()` and reports aggregate normalized-size buckets for that remaining check; it does not pad odd nibbles or strip arbitrary characters. Historical SQLite rows are not rewritten.
- Only completed sessions upload from WarDriver. Failed uploads remain pending in WarDriver's browser storage.
- SQLite is stored at `/data/wardriver.sqlite` inside the container and mounted from `./data`.
- Keep your upload token private and protect the map with an access layer if the recorded GPS locations are sensitive. Anyone who can access the public map can view recorded locations.
- Default `/api/coverage` reads the latest 50,000 geographically located reception records (max 100,000 per request). Older data is still retained in SQLite but may not appear in the combined view beyond that limit.
- Leaflet and OpenStreetMap map tiles require internet access for the map UI.

## Local smoke test

```sh
curl -s http://localhost:8080/health
curl -s 'http://localhost:8080/api/coverage'
```

Upload a small WarDriver session with the same token and confirm the map shows its RSSI samples. Import the directory and check whether likely last-hop repeaters appear. Test on local Docker before handing over the package for TrueNAS.

## Regression tests

Install the declared dependencies in an isolated Python environment, then run:

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

The tests use temporary SQLite databases and synthetic reception fixtures; they do not read or write the persistent `data` directory.

### Verification notes

- All 39 existing and new regression tests pass in the Docker runtime; Python compilation and both inline JavaScript blocks pass syntax checks.
- The rebuilt local image runs on port 8086 with the original `meshcore-location-lab-test-data` volume preserved and the local DEM mounted read-only. Health, root, coverage, planner, repeaters, and hillshade endpoints returned 200; hillshade raster coverage was 100% for the tested planning bounds.
- Terrain rankings were compared with geographic-only rankings against the isolated local dataset; the first two sites matched while the third changed. The raster contains 272 selected tiles and no missing tile packages; the planner still limits LOS checks to 40 candidates and labels this as partial analysis when the grid is larger.
- Local synthetic tests cover weak valley survey cells, terrain-visible ridge scenarios, geographic backhaul gaps, unsurveyed regions, sparse receptions, missing DEM, overlap, invalid GPS/RSSI, read-only database behavior, limits, and repeatability.
- Live TrueNAS/deployment behavior and radio connectivity have not been tested.

- The API now returns all sampled reception points (subject to the existing limit), allowing the browser to filter up to eight repeaters simultaneously. The original single-repeater `repeater` query parameter is no longer applied by `/api/coverage`; WarDriver upload compatibility is unaffected.

### Bounded coverage terrain optimisation

Geographical coverage assessments visit cells in a deterministic spatially
interleaved order, so partial assessments sample different parts of the
planning boundary instead of exhausting the terrain budget row by row.
Returned cells retain their original grid ordering and clipped areas.
Within a terrain-work budget, repeated raster-cell elevations (including
nodata) are cached for that request only, with a cap of 32,768 entries.
Raster priority, DEM resolution, terrain sampling density, work ceilings,
and deadline handling are unchanged. Caching may reduce raster I/O, but
cannot guarantee that a large real-terrain assessment will complete within
the existing 100,000-unit work budget. Incomplete coverage remains unassessed.

### Coverage assessment terrain-work tuning

Coverage assessments use a shared, bounded terrain-work budget. The deployment
setting `COVERAGE_TERRAIN_WORK_UNITS` defaults to `100000` and accepts integers
from 1 to 800000. For a controlled local experiment, try `200000`, `400000`,
and `800000`, restarting the server for each setting. This applies to individual
assessments and the *shared* budget across all sites in one comparison; it does
not change the legacy planner budget or the existing 10-second cooperative
coverage-assessment deadline. Larger budgets may increase CPU use and latency.
Unknown and unfinished cells remain unassessed, never failed coverage.
The setting is server-side only; HTTP clients cannot increase the cap.

### Opt-in illustrative coverage radio profile

The Repeater Planner's Advanced coverage settings include a **Use illustrative
 test radio profile** button. It explicitly fills both endpoint profiles with
22 dBm transmit power, 2 dBi antenna gain (shared for transmit/receive), 1 dB
system losses, -120 dBm receiver sensitivity, and 2 m survey receiver height.
These are **hypothetical test values**, not specifications for UK MeshCore
radios. They are applied only when the user clicks the button, can be edited,
and are stored in the browser like other advanced settings. No historical
WarDriver sessions are needed to screen a candidate's local footprint; the
existing-network scenario remains unknown unless explicitly supplied.
Coverage responses also report consumed and remaining terrain-work units to
help distinguish budget exhaustion from missing DEM and radio configuration.

## D1 survey-aware ingestion (development only)

The optional D1 survey grouping extension is documented in
[README_D1_SURVEY_INGESTION.md](README_D1_SURVEY_INGESTION.md). This feature is
not part of the published C3-R1 release. It preserves legacy uploads and does
not constitute verified repeater connectivity or coverage.

D1-dev.2 adds printable-Unicode survey IDs and authenticated `POST /api/sessions/metadata` for optional metadata-only backfill of already-uploaded sessions. See [README_D1_SURVEY_INGESTION.md](README_D1_SURVEY_INGESTION.md). No RF verification is implied.

### D2-dev.2 (development only): passive evidence and location confirmations

D2 adds an **on-demand**, upload-token-protected repeater location confirmation
panel under Repeater Planner. A repeater is eligible only after at least two
recent D1 survey IDs contain unique likely last-hop route matches. A likely
hash match does not prove direct RF reception, physical identity, or backhaul.
Ambiguous and legacy-only observations do not establish eligibility.

Confirmed coordinates and estimated antenna-height ranges are stored in the
separate `d2_confirmed_locations` table; directory coordinates are preserved.
Confirmation can be corrected or withdrawn. The new coordinates are **not yet
used by the RF engine** and are not exposed by public repeater endpoints.
The existing `UPLOAD_TOKEN` protects candidate listing and all changes; there
are no new user accounts. See `README_D2_LOCATION_CONFIRMATION.md` for details.


### D2-dev.3 (development only) — Map-based repeater locations

The location confirmation UI is now on the **Reception Map**, accessible through **Repeater locations** and heard-only markers. It is removed from the Repeater Planner. Eligibility requires an authenticated on-demand scan and two independent D1 surveys; map placement and height entry remain user-reported, not RF verification. Production remains unchanged. See [README_D2_LOCATION_CONFIRMATION.md](README_D2_LOCATION_CONFIRMATION.md).


## D2-dev.4 RF integration (development)

Authenticated selected-site backhaul inspections can use user-confirmed repeater
coordinates and test both endpoints of estimated antenna-height ranges. Public
requests continue using published directory coordinates. See
[README_D2_RF_INTEGRATION.md](README_D2_RF_INTEGRATION.md). This does not
verify a working radio link or change site ranking.

## Experimental network-aware planning — CRC-Covlib v0.1

The repeater planner now supports CRC-Covlib's native ITU-R
P.1812-7 propagation model alongside the existing strict
terrain and Fresnel screening model.

### Features

- Evidence-supported selection of existing repeaters.
- Network-aware candidate ranking and backhaul assessment.
- Terrain-aware propagation loss calculations.
- Bidirectional RF link budgets.
- Terrain-adjusted wardriving RSSI calibration.
- Configurable minimum RF reliability margin.
- Existing, overlapping and additional coverage comparison.
- Retained Rust acceleration and terrain profile caching.

### RF deployment profiles (Stage 8B)

For native development, set `RF_PROFILE=native` and
`RF_CRC_TERRAIN_DIR=/terrain` (mount the prepared WGS25 terrain there).
Keep the original DEM mount, two CPU equivalents, 1 GiB memory and no
additional swap. The preset enables points-grid planning and fast-area
Site Assessment with the experimental native work budgets. It requires
both the full CRC library and Rust extension in the application image.

`RF_PROFILE=legacy` selects the legacy CRC P.1812 bridge with native area,
grid and stress options disabled by default. It is not strict LOS mode.
`RF_PROFILE=custom`, or an absent profile, preserves existing behaviour.
Explicit environment settings override profile defaults, including the
engine and model; remove conflicting settings when switching profiles.
For an exact rollback, restore the previous image and environment.
The profile does not change `COVERAGE_TERRAIN_WORK_UNITS` or Docker limits.
Profiles are expanded at application startup, not per request.

### Experimental Docker configuration

| Environment variable | Value |
|---|---|
| RF_PROPAGATION_MODEL | crc_p1812 |
| RF_CRC_MIN_MARGIN_DB | 10 |
| RF_C3_NETWORK_AWARE | 1 |
| RF_C3_PROFILE_CACHE | 1 |
| RF_NATIVE_GEOMETRY | 1 |
| RF_NUMERIC_ENGINE | rust |
| RF_GEOMETRY_SIMD | 0 |
| RF_C3_WORKERS | 1 |
| COVERAGE_TERRAIN_WORK_UNITS | 800000 |

Recommended container limits: two CPU cores and 1 GiB RAM.

The legacy propagation model remains available through
RF_PROPAGATION_MODEL=strict.

### Validation and limitations

The strict-mode regression suite and dedicated CRC propagation
tests have passed locally. Real-world propagation accuracy and
production resource consumption remain under evaluation.

Predicted coverage and backhaul are conditional modelling
results, not verified communication outcomes. Building and
vegetation losses are not yet explicitly modelled. The 10 dB
reliability reserve is experimental.

### Network-aware CRC v0.2

- Dedicated packet-only wardriving calibration sampling.
- Improved geographical and survey sampling balance.
- Bounded terrain calibration workload.
- Weak reception highlighted as potential coverage improvement.
- Uncalibrated predicted overlap distinguished visually.
- Corrected candidate ranking description.
- Existing CRC-Covlib and Rust acceleration retained.

No database schema changes or additional Docker environment
variables are required. Production calibration effectiveness
remains under evaluation.

### Network-aware CRC v0.3

- Unified CRC-Covlib P.1812 coverage and C3 backhaul assessment.
- Signal-margin-based candidate ranking.
- Sequential optimisation of multiple repeater locations.
- Reduced duplication of predicted coverage improvements.
- Expanded evidence-supported repeater selection.
- Improved wardriving calibration and uncertainty diagnostics.
- Separate new coverage and signal improvement classifications.
- Improved map colours, coverage legend and radiation favicon.
- Version-independent frontend regression contracts.
- Pinned NumPy and Affine dependencies.

Validation:
- 773 regression tests passed.
- 169 subtests passed.
- Runtime dependency audit passed.
- Dependency compatibility check passed.
- Deprecation warnings reduced from 3758 to 47.

Remaining warnings originate within Rasterio.
Production RF accuracy and performance remain experimental.


### Network-aware CRC v0.3.2

- Simplified plain-English coverage and improvement descriptions.
- Compact repeater and coverage popups.
- Improved popup positioning and mobile readability.
- Consistent map key and coverage terminology.
- Less intrusive planning status banner.
- Expandable technical measurements and nearby reception evidence.
- Updated version badge and frontend cache tags.

Frontend-only release. RF propagation, candidate ranking,
calibration and resource limits remain unchanged.
