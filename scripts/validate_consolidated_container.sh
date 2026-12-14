#!/bin/sh
# Isolated synthetic smoke test; no production data or published ports.
set -eu
image=${1:-meshcore-consolidation:dev}
docker run --rm --cpus=2 --memory=1g --memory-swap=1g \
  --tmpfs /data:rw,mode=1777,size=256m \
  -e DATA_DIR=/data -e RF_PROFILE=native \
  -e RF_CRC_TERRAIN_DIR=/tmp/crc-smoke-terrain \
  -v "$PWD/scripts/smoke_crc_release.py:/app/smoke_crc_release.py:ro" \
  --entrypoint python "$image" /app/smoke_crc_release.py
