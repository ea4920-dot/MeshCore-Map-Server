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
import wardriving.coverage_analysis as coverage_analysis
import _meshcore_rf_native as rf
from rf.crc_engine_config import EngineConfig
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
client = app.test_client()
assert client.get('/health').status_code == 200
assert client.get('/health').get_json() == {'status': 'ok'}
for path in ('/', '/static/css/tactical-workbench.css', '/static/js/repeater-planner.js', '/static/js/terrain-admin.js'):
    assert client.get(path).status_code == 200, path
print('Native synthetic terrain smoke PASS', p, rf.cpu_geometry_features())
