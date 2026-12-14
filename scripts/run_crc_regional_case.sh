#!/bin/bash
set -euo pipefail
if [ "$#" -ne 2 ]; then echo "Usage: $0 request.json wardriver.sqlite" >&2; exit 1; fi
arch=${ARCH:-arm64}
runs=${RUNS:-3}
case "$arch" in arm64|amd64) ;; *) exit 1;; esac
out=$(mktemp -d "$PWD/crc-planner-results.XXXXXX")
python3 - "$1" "$2" "$out" <<'PY'
import json, sqlite3, sys
from pathlib import Path
req, db, out = map(Path, sys.argv[1:])
payload = json.loads(req.read_text())
assert set(payload) == {'planning', 'assessment'}, 'Expected C3 request JSON'
(out/'request.json').write_text(json.dumps(payload))
with sqlite3.connect(db.resolve().as_uri()+'?mode=ro', uri=True) as src:
    with sqlite3.connect(out/'wardriver.sqlite') as dst:
        src.backup(dst)
PY
chmod 755 "$out"
chmod 644 "$out/request.json" "$out/wardriver.sqlite"
for ((i=1;i<=runs;i++)); do
  for mode in ${MODES:-legacy points points_grid areas}; do
    engine=full; area=0; grid=0
    if [ "$mode" = legacy ]; then engine=legacy; fi
    if [ "$mode" = areas ]; then area=1; grid=1; fi
    if [ "$mode" = points_grid ]; then grid=1; fi
    echo "Run $i | $mode | $arch"
    mounts=(-v "$PWD/planning:/app/planning:ro" -v "$PWD/rf:/app/rf:ro" -v "$PWD/network:/app/network:ro" -v "$PWD/wardriving:/app/wardriving:ro")
    for f in rf/crc_engine_config.py rf/crc_full_adapter.py planning/repeater_planner.py rf/coverage_assessment.py rf/coverage_grid.py planning/assessment_service.py planning/planner_endpoint.py; do
      mounts+=(-v "$PWD/$f:/app/$f:ro")
    done
    docker run --rm --platform "linux/$arch" --cpus=2 --memory=1g --memory-swap=1g \
      --tmpfs /data:rw,mode=1777,size=256m \
      -e DATA_DIR=/data -e DEM_DATA_DIR=/original -e RF_CRC_TERRAIN_DIR=/terrain \
      -e RF_CRC_ENGINE="$engine" -e RF_PROPAGATION_MODEL=crc_p1812 \
      -e RF_C3_NETWORK_AWARE=1 -e RF_C3_WORKERS=1 -e RF_NUMERIC_ENGINE=rust \
      -e RF_C3_PROFILE_CACHE=1 -e RF_NATIVE_GEOMETRY=1 -e RF_GEOMETRY_SIMD=0 \
      -e RF_CRC_NATIVE_AREA="$area" -e RF_CRC_NATIVE_GRID="$grid" -e RF_CRC_TERRAIN_STEP_M=50 \
      -e RF_CRC_NATIVE_STRESS="${NATIVE_STRESS:-1}" -e BENCH_MODE="$mode" -v "$out:/fixture:ro" \
      -v "$PWD/dem-data:/original:ro" -v "$PWD/dem-data-crc-variants/wgs25-nearest:/terrain:ro" \
      "${mounts[@]}" -v "$PWD/scripts/benchmark_crc_regional.py:/app/benchmark_crc_planner.py:ro" \
      --entrypoint python "${IMAGE:-meshcore-map-server:consolidation04-$arch}" /app/benchmark_crc_planner.py \
      | tee "$out/$mode-$i.log"
  done
done
python3 - "$out" <<'PY'
import json, statistics, sys
from pathlib import Path
p=Path(sys.argv[1]); summary={}
for mode in ('legacy','points','points_grid','areas'):
    rows=[json.loads(line.removeprefix('BENCH_RESULT ')) for f in sorted(p.glob(mode+'-*.log')) for line in f.read_text().splitlines() if line.startswith('BENCH_RESULT ')]
    if not rows: continue
    summary[mode]={'median_seconds':statistics.median(r['seconds'] for r in rows), 'runs':[{k:v for k,v in r.items() if k!='report'} for r in rows]}
(p/'summary.json').write_text(json.dumps(summary,indent=2))
print(json.dumps(summary,indent=2)); print('Results:',p)
PY
