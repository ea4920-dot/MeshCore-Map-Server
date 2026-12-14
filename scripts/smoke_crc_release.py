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

# Exercise the actual native area API, not just library loading.
area = engine.area(a, (51.55, -1.80, 51.59, -1.76), 5, 5)
assert len(area.rows) == 25
valid = 0
for lat, lon, result in area.rows:
    reference = engine.point(a, (lat, lon))
    assert (result.loss_db is None) == (reference.loss_db is None)
    if result.loss_db is not None:
        assert abs(result.loss_db - reference.loss_db) < .01
        valid += 1
assert valid >= 24
# Outside the synthetic DEM, a path must not be reported as valid.
missing = engine.point(a, (51.70, -1.77841))
assert missing.loss_db is None, missing
print('Native area and missing terrain smoke PASS', valid)
