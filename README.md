# MeshCore Map Server v0.2 — TrueNAS / Docker

A compatible update to the original WarDriver map server. It keeps the existing `/api/sessions` upload contract, session IDs, SQLite tables, and persistent `./data` directory.

## What's new

- Combined reception map across uploaded sessions; session selector still works.
- Heatmap / Dots / Both display. The heatmap is an aggregation of **measured** GPS/RSSI samples into map-scale cells; it does **not** predict unsurveyed coverage.
- Server-side MeshCore flood-route **likely last-hop** matching using 1-, 2-, or 3-byte routing hashes from uploaded `payload_hex`.
- Alphabetically sorted, searchable **heard-only** repeater multi-selection (up to 8), populated from uniquely attributed receptions. Each repeater has a consistent colour within the selected dataset, with opacity determined by measured RSSI. Other directory repeaters are retained for lookup, not listed as heard.
- Optional observed-overlap outlines for sampled map cells containing uniquely attributed receptions from two or more selected repeaters. These do not imply predicted coverage.
- Repeater directory is imported once by an administrator; all users see consistent names.

**Protocol limitation:** MeshCore's received radio event has no authenticated immediate-transmitter ID. A unique last flood-path hash is only a *likely* previous repeater. Direct-routed packets and ambiguous matches are not assigned. An unmatched packet remains on the general reception map.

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

## v0.3.0 verification notes

- Python source and browser JavaScript pass syntax checks; routing classification was exercised with synthetic cases.
- Live TrueNAS/Docker deployment and browser UI interactions have not been tested in this build environment. Verify with recorded sessions before production use.
- The API now returns all sampled reception points (subject to the existing limit), allowing the browser to filter up to eight repeaters simultaneously. The original single-repeater `repeater` query parameter is no longer applied by `/api/coverage`; WarDriver upload compatibility is unaffected.
