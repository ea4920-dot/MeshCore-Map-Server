# Local OS Terrain 50 data

The local files in this directory are deliberately excluded from Git and the Docker build. Keep the official archive in `source/` and the generated regional GeoTIFF here, then mount this directory read-only as `/dem` with `DEM_DATA_DIR=/dem`.

## Source and licence

Download the OS Terrain 50 Grid and ASCII Grid product from the [OS Data Hub Terrain 50 download page](https://osdatahub.os.uk/data/downloads/open/Terrain50). The downloaded national package is `terr50_gagg_gb.zip`; it contains individual 10 km tile ZIP files. OS OpenData is made available under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/). Attribute this local dataset as: **Contains OS data © Crown copyright and database right 2026**.

The application uses a locally prepared 50 m elevation mosaic in British National Grid (EPSG:27700). No OS credentials, paid service, or network access is needed during planning.

The current local source archive is the `20260529` grid release (161,706,566 bytes; SHA-256 `d03e91d3adcf5927b2f2e2ef0d7b6ccf18a2e63728d6ebef83c6c9aa2a3c64a7`). The 50 km buffered Swindon/Oxfordshire area selected 272 10 km tiles, with no missing tile packages:

- SO40–SO47, SO50–SO57, SO60–SO67, SO70–SO77, SO80–SO87, SO90–SO97
- SP00–SP07, SP10–SP17, SP20–SP27, SP30–SP37, SP40–SP47, SP50–SP57, SP60–SP67, SP70–SP77, SP80–SP87, SP90–SP97
- ST42–ST49, ST52–ST59, ST62–ST69, ST72–ST79, ST82–ST89, ST92–ST99
- SU02–SU09, SU12–SU19, SU22–SU29, SU32–SU39, SU42–SU49, SU52–SU59, SU62–SU69, SU72–SU79, SU82–SU89, SU92–SU99
- TL00–TL07 and TQ02–TQ09

The OS ASCII grids have 200×200 samples at 50 m spacing and do not include a NODATA header. The VRT/mosaic uses `-9999` only for absent source-tile coverage; the sampled tiles themselves contain real elevation values. A location outside all raster tiles or with a declared GeoTIFF nodata value remains unavailable.

## Prepare the Swindon/Oxfordshire study-area mosaic

From the repository root, after downloading the official archive to `dem-data/source/terr50_gagg_gb.zip`, run:

```sh
docker build -t meshcore-map-server:0.4.0-dev .
docker run --rm --user 0:0 \
  -v "$PWD/dem-data:/dem" \
  -v "$PWD/scripts/prepare_os_terrain50.py:/tools/prepare_os_terrain50.py:ro" \
  --entrypoint python3 meshcore-map-server:0.4.0-dev \
  /tools/prepare_os_terrain50.py
```

The script transforms the default WGS84 planning bounds to British National Grid, expands them by 50 km for candidate-to-repeater paths, selects intersecting 10 km tiles from the national archive, validates their 50 m grid headers, and creates `dem-data/os_terrain50_swindon_oxfordshire.tif`. Change `--bounds WEST SOUTH EAST NORTH` or `--buffer-km` to prepare another bounded area. Existing files in `tiles/` are not used unless selected from the archive during the run.

To inspect the generated raster:

```sh
docker run --rm -v "$PWD/dem-data:/dem:ro" \
  --entrypoint gdalinfo meshcore-map-server:0.4.0-dev \
  /dem/os_terrain50_swindon_oxfordshire.tif
```

Mount the directory into the isolated local application container with `-e DEM_DATA_DIR=/dem -v "$PWD/dem-data:/dem:ro"`. Missing tiles and raster nodata stay unavailable; they must never be treated as sea-level or zero elevation. Terrain visibility remains an approximate planning aid, not proof of radio coverage, permission, power, or site suitability.
