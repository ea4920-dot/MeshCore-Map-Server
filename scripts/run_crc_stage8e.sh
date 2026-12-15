#!/bin/bash
set -euo pipefail
if [ "$#" -ne 2 ]; then echo "Usage: $0 request.json wardriver.sqlite" >&2; exit 1; fi
out=$(mktemp -d "$PWD/crc-regional.XXXXXX")
python3 - "$1" "$out" <<'PY'
import copy,json,math,sys
from pathlib import Path
base=json.loads(Path(sys.argv[1]).read_text()); out=Path(sys.argv[2]); a=base['planning']['area']; lat=(a['south']+a['north'])/2; lon=(a['west']+a['east'])/2
for name,span in [('P01',None),('P02',20),('P03',40),('P04',60),('P06',98)]:
    p=copy.deepcopy(base)
    if span:
        dy=span/222.39; dx=dy/math.cos(math.radians(lat)); bounds=dict(south=lat-dy,north=lat+dy,west=lon-dx,east=lon+dx)
        p['planning']['area']=bounds; p['assessment']['boundary']=bounds
    (out/(name+'.json')).write_text(json.dumps(p))
PY
for case in ${CASES:-P03 P04 P06}; do
  echo "Regional case $case"
  RUNS=${RUNS:-3} bash scripts/run_crc_stage8e_case.sh "$out/$case.json" "$2" | tee "$out/$case.log"
done
echo "Matrix logs: $out"

SPANS="10 20" RUNS=${RUNS:-3} MODES="points fast_areas" bash scripts/run_crc_site_benchmark.sh | tee "$out/site.log"
