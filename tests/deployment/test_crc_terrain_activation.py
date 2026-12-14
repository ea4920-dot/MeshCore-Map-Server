import json
import sys
from pathlib import Path
import numpy as np
import rasterio
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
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
    # A rejected upload is moved aside so automatic activation does not retry it forever.
    assert not pending.exists()
    assert pending.with_name('failed-uploaded-terrain.tif').read_bytes() == b'invalid'
    status = json.loads((tmp_path/'terrain-activation-status.json').read_text())
    assert status['state'] == 'active' and status['upload_error']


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
    assert not pending.exists()


def _write_dem(path, elevation=100):
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path, 'w', driver='GTiff', width=20, height=20, count=1, dtype='float32', crs='EPSG:4326', transform=from_origin(-1.8,51.6,.00045,.00045), nodata=-9999) as d:
        d.write(np.full((20,20),elevation,dtype='float32'),1)


def test_status_reports_awaiting_terrain(tmp_path):
    env = dict(DATA_DIR=str(tmp_path), DEM_DATA_DIR=str(tmp_path/'dem'), RF_CRC_TERRAIN_DIR=str(tmp_path/'dem-crc'))
    activate(dict(env))
    status = json.loads((tmp_path/'terrain-activation-status.json').read_text())
    assert status['state'] == 'awaiting_terrain'
    assert status['terrain_error'] is None and status['updated_at']


def test_preparation_failure_falls_back_to_bootstrap_instead_of_crashing(tmp_path):
    """A changed unmanaged DEM used to raise at startup and crash-loop the container."""
    env = dict(DATA_DIR=str(tmp_path), DEM_DATA_DIR=str(tmp_path/'dem'), RF_CRC_TERRAIN_DIR=str(tmp_path/'dem-crc'),
               RF_CRC_ENGINE='full', RF_PROPAGATION_MODEL='crc_p1812')
    _write_dem(tmp_path/'dem'/'a.tif', 100)
    assert 'RF_CRC_BOOTSTRAP' not in activate(dict(env))
    _write_dem(tmp_path/'dem'/'a.tif', 120)
    result = activate(dict(env))
    assert result['RF_CRC_BOOTSTRAP'] == '1' and result['RF_CRC_ENGINE'] == 'legacy'
    status = json.loads((tmp_path/'terrain-activation-status.json').read_text())
    assert status['state'] == 'failed' and 'differs' in status['terrain_error']


def test_reactivation_restores_operator_configuration(tmp_path):
    """Bootstrap downgrades the engine; activating a later upload must restore native mode."""
    from activate_crc_terrain import restore_original_environment
    env = dict(DATA_DIR=str(tmp_path), DEM_DATA_DIR=str(tmp_path/'dem'), RF_CRC_TERRAIN_DIR=str(tmp_path/'dem-crc'),
               RF_CRC_ENGINE='full', RF_PROPAGATION_MODEL='crc_p1812')
    first = activate(restore_original_environment(dict(env)))
    assert first['RF_CRC_BOOTSTRAP'] == '1' and first['RF_CRC_ENGINE'] == 'legacy'
    _write_dem(tmp_path/'terrain-pending'/'uploaded-terrain.tif')
    second = activate(restore_original_environment(dict(first)))
    assert 'RF_CRC_BOOTSTRAP' not in second
    assert second['RF_CRC_ENGINE'] == 'full' and second['RF_PROPAGATION_MODEL'] == 'crc_p1812'
    assert Path(second['RF_CRC_TERRAIN_DIR'], 'uploaded-terrain.tif').is_file()
    third = activate(restore_original_environment(dict(second)))
    assert third['RF_CRC_TERRAIN_DIR'] == second['RF_CRC_TERRAIN_DIR']
