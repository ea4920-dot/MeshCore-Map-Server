from pathlib import Path
import importlib.util
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

spec = importlib.util.spec_from_file_location('prepare_crc_startup', Path(__file__).resolve().parents[1]/'scripts/prepare_crc_startup.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_prepare_and_reuse(tmp_path):
    source = tmp_path/'dem'; source.mkdir()
    target = tmp_path/'prepared'
    f = source/'flat.tif'
    with rasterio.open(f, 'w', driver='GTiff', width=20, height=20, count=1, dtype='float32', crs='EPSG:4326', transform=from_origin(-1.8,51.6,.00045,.00045), nodata=-9999.) as d:
        d.write(np.full((20,20),100,dtype='float32'),1)
    module.prepare(source,target)
    with rasterio.open(target/f.name) as d:
        assert d.crs.to_epsg()==4326
        assert d.res == pytest.approx((.000225,.000225))
        values = d.read(1, masked=True)
        assert d.nodata == -9999.
        assert values.count() == 1600
        assert np.all(values.compressed() == 100)
        assert d.width in (40, 41)
        assert d.height in (40, 41)
        assert np.all(values[:40, :40].mask == False)
        assert np.all(values[40:, :].mask)
        assert np.all(values[:, 40:].mask)
    before = (target/f.name).stat().st_mtime_ns
    module.prepare(source,target)
    assert (target/f.name).stat().st_mtime_ns == before
    with rasterio.open(f,'r+') as d:
        d.write(np.full((20,20),110,dtype='float32'),1)
    with pytest.raises(ValueError,match='differs'):
        module.prepare(source,target)
    assert (target/f.name).stat().st_mtime_ns == before


def test_empty_source(tmp_path):
    source=tmp_path/'dem'; source.mkdir()
    with pytest.raises(ValueError,match='1 to 16'):
        module.prepare(source,tmp_path/'prepared')
    assert not (tmp_path/'prepared').exists()
