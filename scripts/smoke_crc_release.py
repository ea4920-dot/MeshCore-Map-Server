"""Synthetic terrain smoke test, independent of private DEM data."""
from pathlib import Path
import numpy as np
import rasterio
from rasterio.transform import from_origin

terrain = Path('/tmp/crc-smoke-terrain')
terrain.mkdir(exist_ok=True)
with rasterio.open(terrain / 'flat.tif', 'w', driver='GTiff', width=400,
                   height=400, count=1, dtype='float32', crs='EPSG:4326',
                   transform=from_origin(-1.85, 51.65, .0004, .0004),
                   nodata=-9999) as dst:
    dst.write(np.full((400, 400), 100, dtype='float32'), 1)
from app import app
import coverage_analysis
import _meshcore_rf_native as rf
from crc_engine_config import EngineConfig
import math
config = EngineConfig.from_env()
assert config.mode == 'full'
engine = config.initialise()
a = (51.56692, -1.77841)
b = (51.57591321012636, -1.77841)
p = engine.point(a, b)
q = engine.point(a, b)
assert p.status == q.status == 0 and math.isfinite(p.loss_db)
assert 50 < p.loss_db < 200 and abs(p.loss_db-q.loss_db) < .001
# The coverage picture must agree with the single-path engine result.
import time
from site_heatmap import MISSING, native_signal_grid
grid = native_signal_grid(config, *a, 12, 27, 869.618, time.monotonic()+60)
size, half = grid['size'], (grid['size']-1)//2
near = half*size + half + 4
lon = a[1] + 4/half*(grid['bounds']['east']-a[1])
direct = engine.point(a, (a[0], lon))
assert abs(grid['values'][near]/10 - (27-direct.loss_db)) < .11
assert MISSING in grid['values'] and len(grid['values']) == size*size
client = app.test_client()
assert client.get('/health').status_code == 200
assert client.get('/health').get_json() == {'status': 'ok'}
for path in ('/', '/static/css/tactical-workbench.css', '/static/js/repeater-planner.js', '/static/js/terrain-admin.js'):
    assert client.get(path).status_code == 200, path
print('Native synthetic terrain smoke PASS', p, rf.cpu_geometry_features())
