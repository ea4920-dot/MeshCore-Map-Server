import os
from unittest.mock import patch
import pytest
from rf.crc_engine_config import native_site_scope, native_area_enabled, native_grid_enabled
from rf.coverage_grid import generate_assessment_grid

@pytest.mark.parametrize('engine,flag,expected', [('full','1',True),('legacy','1',False),('full','0',False)])
def test_site_scope(engine, flag, expected):
    env = dict(RF_CRC_ENGINE=engine, RF_PROPAGATION_MODEL='crc_p1812', RF_CRC_SITE_AREA=flag, RF_CRC_NATIVE_AREA='0', RF_CRC_NATIVE_GRID='0')
    with patch.dict(os.environ, env):
        assert not native_area_enabled()
        with pytest.raises(RuntimeError):
            with native_site_scope():
                assert native_area_enabled() == expected
                assert native_grid_enabled() == expected
                grid = generate_assessment_grid(dict(west=-1.8,east=-1.75,south=51.55,north=51.59),1000)
                assert (grid['projection'] == 'regular_geographic_spherical') == expected
                raise RuntimeError('cleanup')
        assert not native_area_enabled()
        assert not native_grid_enabled()
