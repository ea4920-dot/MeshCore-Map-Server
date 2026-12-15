#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(uname -m) == x86_64 ]] || { echo 'Run on native Intel Linux host'; exit 2; }
[[ $# == 2 ]] || { echo 'Usage: request.json synthetic.sqlite'; exit 2; }
image=${IMAGE:-ghcr.io/ea4920-dot/meshcore-map-server:network-aware-crc-v0.4.0-rc1}
docker pull --platform linux/amd64 "$image"
[[ $(docker image inspect "$image" --format '{{.Architecture}}') == amd64 ]]
[[ $(docker info --format '{{.Architecture}}') == x86_64 ]]
runs=${RUNS:-3}
[[ $runs =~ ^[1-9][0-9]*$ ]]
out=$(mktemp -d "$PWD/crc-intel-results.XXXXXX")
chmod 755 "$out"
{ uname -a; lscpu; docker version; docker image inspect "$image" --format '{{.Id}}'; } > "$out/hardware.txt"
python3 - "$1" "$2" "$out" <<'PY'
import copy,json,math,sqlite3,sys
from pathlib import Path
req,db,out=map(Path,sys.argv[1:]); base=json.loads(req.read_text()); a=base['planning']['area']; lat=(a['south']+a['north'])/2; lon=(a['west']+a['east'])/2
for span in (40,60,98):
 p=copy.deepcopy(base); dy=span/222.39; dx=dy/math.cos(math.radians(lat)); b=dict(south=lat-dy,north=lat+dy,west=lon-dx,east=lon+dx); p['planning']['area']=b; p['assessment']['boundary']=b
 (out/f'{span}.json').write_text(json.dumps(p))
with sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True) as src:
 with sqlite3.connect(out/'wardriver.sqlite') as dst: src.backup(dst)
PY
chmod 644 "$out"/*.json "$out/wardriver.sqlite"
for f in dem-data dem-data-crc-variants/wgs25-nearest; do test -d "$f"; done
for workload in ${WORKLOADS:-planner40 planner60 planner98 coverage10 coverage20 network12}; do
 for ((i=1;i<=runs;i++)); do
  args=(); mode=fast_areas
  case "$workload" in
   planner40|planner60|planner98) span=${workload#planner}; mode=points_grid; script=benchmark_crc_regional.py; args+=(-v "$out:/fixture:ro" -e "PLANNER_SPAN=$span"); cmd='python /app/bench_stage10b.py';;
   coverage10|coverage20) script=benchmark_crc_site.py; args+=(-e "SPAN_KM=${workload#coverage}"); cmd='python /app/bench_stage10b.py';;
   network12) script=benchmark_crc_network_site.py; args+=(-e SITE_HEIGHT=12 -v "$out/wardriver.sqlite:/fixture.sqlite:ro"); cmd='cp /fixture.sqlite /data/wardriver.sqlite && python /app/bench_stage10b.py';;
   *) exit 2;;
  esac
  echo "$workload run $i"
  docker run --rm --platform linux/amd64 --cpus=2 --memory=1g --memory-swap=1g \
   --tmpfs /data:rw,mode=1777,size=256m -e DATA_DIR=/data -e DEM_DATA_DIR=/original \
   -e RF_PROFILE=native -e RF_CRC_TERRAIN_DIR=/terrain -e RF_GEOMETRY_SIMD=0 -e BENCH_MODE="$mode" \
   -v "$PWD/dem-data:/original:ro" -v "$PWD/dem-data-crc-variants/wgs25-nearest:/terrain:ro" \
   -v "$PWD/scripts/$script:/app/bench_stage10b.py:ro" "${args[@]}" \
   --entrypoint sh "$image" -c "$cmd" > "$out/$workload-$i.log" 2>&1 || { cat "$out/$workload-$i.log"; exit 1; }
  python3 - "$out/$workload-$i.log" <<'PY'
import json,sys
r=[json.loads(l[13:]) for l in open(sys.argv[1]) if l.startswith('BENCH_RESULT ')]; assert len(r)==1
r=r[0]; r.pop('report',None); print(json.dumps(r))
PY
 done
done
python3 - "$out" <<'PY'
import json,statistics,sys
from pathlib import Path
p=Path(sys.argv[1]); groups={}
for f in sorted(p.glob('*.log')):
 for l in f.read_text().splitlines():
  if l.startswith('BENCH_RESULT '):
   r=json.loads(l[13:]); r.pop('report',None); groups.setdefault(f.stem.rsplit('-',1)[0],[]).append(r)
(p/'summary.json').write_text(json.dumps({k:{'median_seconds':statistics.median(r['seconds'] for r in v),'runs':v} for k,v in groups.items()},indent=2))
print('Results:',p)
PY
