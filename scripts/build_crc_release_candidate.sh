#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
archs=${ARCHS:-amd64 arm64}
for f in Dockerfile rf/crc_engine_config.py rf/crc_full_adapter.py scripts/prepare_crc_arm64.py scripts/crc_ml_disabled.cpp vendor/crc-full/Makefile; do
  test -f "$f" || { echo "Missing $f" >&2; exit 1; }
done
test -d dem-data
test -d dem-data-crc-variants/wgs25-nearest
python3 scripts/audit_runtime_dependencies.py --check
git diff --check
for arch in $archs; do
  case "$arch" in amd64|arm64) ;; *) exit 2;; esac
  image="meshcore-map-server:stage10a-$arch"
  docker buildx build --platform "linux/$arch" --load -t "$image" .
  test "$(docker image inspect "$image" --format '{{.Architecture}}')" = "$arch"
  docker run --rm --platform "linux/$arch" --cpus=2 --memory=1g --memory-swap=1g \
    --tmpfs /data:rw,mode=1777,size=256m \
    -e DATA_DIR=/data -e RF_PROFILE=native -e RF_CRC_TERRAIN_DIR=/terrain \
    -v "$PWD/dem-data:/original:ro" -e DEM_DATA_DIR=/original \
    -v "$PWD/dem-data-crc-variants/wgs25-nearest:/terrain:ro" \
    --entrypoint python "$image" -c 'from app import app; from rf.crc_engine_config import EngineConfig; c=EngineConfig.from_env(); assert c.mode=="full"; e=c.initialise(); p=e.point((51.56692,-1.77841),(51.57591321012636,-1.77841)); print(p); assert p.status==0 and abs(p.loss_db-92.51238315859898)<0.001; r=app.test_client().get("/health"); assert r.status_code==200; print("Release candidate smoke test PASS")'
done
