from unittest.mock import patch
import pytest
from rf.crc_engine_config import EngineConfig, native_site_scope, native_area_results
from rf.crc_full_adapter import PathResult
from rf.coverage_screening import screen_radio_path, create_terrain_work_budget

@pytest.mark.parametrize('status,flag,site,fast', [(0,'1','1',True),(0,'0','1',False),(0,'1','0',False),(2,'1','1',False)])
def test_site_area_loss_only(tmp_path, status, flag, site, fast):
    env=dict(RF_CRC_ENGINE='full', RF_PROPAGATION_MODEL='crc_p1812', RF_CRC_SITE_AREA=site, RF_CRC_SITE_FAST_AREA=flag, RF_CRC_TERRAIN_DIR=str(tmp_path))
    first=(51.5,-1.8); second=(51.51,-1.8)
    profile=dict(transmit_power_dbm=22,transmit_antenna_gain_dbi=3,transmit_system_loss_db=.5,receive_antenna_gain_dbi=3,receive_system_loss_db=.5,receiver_sensitivity_dbm=-125)
    with patch.dict('os.environ',env):
        key=(EngineConfig.from_env(),first,12,2,869.618)
        with native_site_scope(), native_area_results((key,{second:PathResult(100 if status==0 else None,status)})):
            with patch('rf.coverage_screening._terrain_result',return_value=dict(geometric_los=True,fresnel_status='clear',minimum_fresnel_clearance_m=3,minimum_fresnel_clearance_ratio=1,terrain_failure_reason=None,basic_transmission_loss_db=100)) as fallback:
                result=screen_radio_path(first,second,12,2,869.618,profile,profile,0,.6,network_assumptions_available=True,budget=create_terrain_work_budget())
                assert fallback.called is not fast
                assert result['state']=='pass'
                assert result['geometric_los'] is (None if fast else True)
