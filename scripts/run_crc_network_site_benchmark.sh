#!/bin/bash
set -euo pipefail
arch=${ARCH:-arm64}
runs=${RUNS:-3}
out=$(mktemp -d "$PWD/crc-network-site-results.XXXXXX")
if [ "$#" -ne 1 ]; then echo "Usage: $0 synthetic.sqlite" >&2; exit 2; fi
python3 - "$1" "$out/fixture.sqlite" <<'PYFIX'
import sqlite3, sys
from pathlib import Path
with sqlite3.connect(Path(sys.argv[1]).resolve().as_uri()+'?mode=ro', uri=True) as src:
    with sqlite3.connect(sys.argv[2]) as dst:
        src.backup(dst)
PYFIX
chmod 644 "$out/fixture.sqlite"
for span in ${HEIGHTS:-12}; do
 for ((i=1;i<=runs;i++)); do
  for mode in ${MODES:-points areas fast_areas}; do
   engine=full; site=0; fast=0; grid=1
   case "$mode" in
    legacy) engine=legacy; grid=0;;
    points) ;;
    areas) site=1;;
    fast_areas) site=1; fast=1;;
    *) exit 2;;
   esac
   mounts=(-v "$PWD/planning:/app/planning:ro" -v "$PWD/rf:/app/rf:ro" -v "$PWD/network:/app/network:ro" -v "$PWD/wardriving:/app/wardriving:ro")
   for f in app.py rf/crc_engine_config.py rf/crc_full_adapter.py planning/repeater_planner.py rf/coverage_assessment.py rf/coverage_screening.py rf/coverage_grid.py planning/assessment_service.py planning/planner_endpoint.py; do
    test -f "$f"
    mounts+=(-v "$PWD/$f:/app/$f:ro")
   done
   echo "Site height $span m | $mode | run $i | $arch"
   docker run --rm --platform "linux/$arch" --cpus=2 --memory=1g --memory-swap=1g \
    --tmpfs /data:rw,mode=1777,size=256m \
    -e DATA_DIR=/data -e DEM_DATA_DIR=/original -e RF_CRC_TERRAIN_DIR=/terrain \
    -e RF_PROFILE=native -e RF_CRC_SITE_STRESS=1 -e RF_CRC_ENGINE="$engine" -e RF_PROPAGATION_MODEL=crc_p1812 \
    -e RF_CRC_NATIVE_AREA=0 -e RF_CRC_NATIVE_GRID="$grid" -e RF_CRC_SITE_AREA="$site" -e RF_CRC_SITE_FAST_AREA="$fast" \
    -e RF_CRC_TERRAIN_STEP_M=50 -e RF_C3_WORKERS=1 -e RF_C3_NETWORK_AWARE=1 -e RF_NUMERIC_ENGINE=rust \
    -e RF_C3_PROFILE_CACHE=1 -e RF_NATIVE_GEOMETRY=1 -e RF_GEOMETRY_SIMD=0 \
    -e BENCH_MODE="$mode" -e SITE_HEIGHT="$span" \
    -v "$PWD/dem-data:/original:ro" -v "$PWD/dem-data-crc-variants/wgs25-nearest:/terrain:ro" \
    "${mounts[@]}" -v "$PWD/scripts/benchmark_crc_network_site.py:/app/benchmark_crc_network_site.py:ro" \
    -v "$out/fixture.sqlite:/fixture.sqlite:ro" \
    --entrypoint sh "${IMAGE:-meshcore-map-server:consolidation04-$arch}" -c 'cp /fixture.sqlite /data/wardriver.sqlite && python /app/benchmark_crc_network_site.py'  > "$out/$span-$mode-$i.log" 2>&1 || { cat "$out/$span-$mode-$i.log"; echo "Failed: $out"; exit 1; }
   python3 - "$out/$span-$mode-$i.log" <<'PY'
import json,sys
for line in open(sys.argv[1]):
 if line.startswith('BENCH_RESULT '):
  r=json.loads(line[13:]); r.pop('report'); print(json.dumps(r))
PY
  done
 done
done
python3 - "$out" <<'PY'
import json,statistics,sys
from pathlib import Path
p=Path(sys.argv[1]); groups={}
for f in sorted(p.glob('*.log')):
 for line in f.read_text().splitlines():
  if line.startswith('BENCH_RESULT '):
   r=json.loads(line[13:]); r.pop('report'); groups.setdefault(str(r['height'])+'-'+r['mode'],[]).append(r)
summary={k:dict(median_seconds=statistics.median(r['seconds'] for r in rows),runs=rows) for k,rows in groups.items()}
(p/'summary.json').write_text(json.dumps(summary,indent=2)); print('Results:',p)
PY
