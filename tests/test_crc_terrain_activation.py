import sys
from pathlib import Path
import numpy as np
import rasterio
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from activate_crc_terrain import activate


def test_bootstrap_and_activation(tmp_path):
    env = dict(DATA_DIR=str(tmp_path), DEM_DATA_DIR=str(tmp_path/'dem'), RF_CRC_TERRAIN_DIR=str(tmp_path/'dem-crc'))
    assert activate(dict(env))['RF_CRC_BOOTSTRAP'] == '1'
    pending = tmp_path/'terrain-pending'/'uploaded-terrain.tif'
    pending.parent.mkdir()
    with rasterio.open(pending, 'w', driver='GTiff', width=20, height=20, count=1, dtype='float32', crs='EPSG:4326', transform=from_origin(-1.8,51.6,.00045,.00045), nodata=-9999) as d:
        d.write(np.full((20,20),100,dtype='float32'),1)
    active = activate(dict(env))
    assert 'RF_CRC_BOOTSTRAP' not in active
    assert not pending.exists()
    assert Path(active['RF_CRC_TERRAIN_DIR'], pending.name).is_file()
    pending.write_bytes(b'invalid')
    assert activate(dict(env))['RF_CRC_TERRAIN_DIR'] == active['RF_CRC_TERRAIN_DIR']
    assert pending.exists()


def test_retention_after_success_only(tmp_path):
    env = dict(DATA_DIR=str(tmp_path), DEM_DATA_DIR=str(tmp_path/'dem'), RF_CRC_TERRAIN_DIR=str(tmp_path/'dem-crc'))
    pending = tmp_path/'terrain-pending'/'uploaded-terrain.tif'
    pending.parent.mkdir()
    generations = []
    for elevation in (100, 110, 120):
        with rasterio.open(pending, 'w', driver='GTiff', width=20, height=20, count=1, dtype='float32', crs='EPSG:4326', transform=from_origin(-1.8,51.6,.00045,.00045), nodata=-9999) as d:
            d.write(np.full((20,20),elevation,dtype='float32'),1)
        active = activate(dict(env))
        generations.append(Path(active['RF_CRC_TERRAIN_DIR']).parent)
    assert not generations[0].exists()
    assert all(p.is_dir() for p in generations[1:])
    pending.write_bytes(b'invalid')
    assert activate(dict(env))['RF_CRC_TERRAIN_DIR'] == active['RF_CRC_TERRAIN_DIR']
    assert all(p.is_dir() for p in generations[1:])
    assert pending.exists()
