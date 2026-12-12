# Stage 10D: opt-in startup terrain preparation

Install from repository root: `python3 apply_stage10d.py`. Stage the changed Dockerfile, app.py, scripts/start_server.sh, scripts/prepare_crc_startup.py and tests/test_crc_startup_terrain.py. Rebuild before deploying.

For a dedicated test stack with a writable /data volume, place original GeoTIFFs in /data/dem before startup. Set RF_CRC_AUTO_PREPARE=1, RF_PROFILE=native, DEM_DATA_DIR=/data/dem, RF_CRC_TERRAIN_DIR=/data/dem-crc. Remove the separate /terrain mount only in that test stack. Keep the existing CPU and memory restrictions. The target must not already exist unless created by this script from the same source. No source data is removed. To replace terrain, stop all processes sharing that volume, replace original DEM offline, move the prepared directory aside, then restart. Live uploads are rejected with HTTP 409 in opt-in mode. Do not enable on an empty volume. Legacy and existing manually prepared deployments are unchanged when the flag is absent. Do not run multiple writers against the same volume.

This is a startup-only implementation; automatic conversion after browser upload and ITU digital maps remain outstanding. The 100-million-pixel cap and 64 MiB GDAL cache/warp limits are safeguards, not proof of peak memory compliance.
