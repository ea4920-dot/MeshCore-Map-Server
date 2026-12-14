"""Native site screening parity, including DEM boundary paths."""
import json
import math
import os
import time
from rf.crc_full_adapter import FullCRC
from rf.crc_engine_config import EngineConfig, native_site_scope, native_area_results
from rf.coverage_screening import screen_radio_path, create_terrain_work_budget

TX = (51.56692, -1.77841)
PROFILE = dict(transmit_power_dbm=22, transmit_antenna_gain_dbi=3,
               transmit_system_loss_db=.5, receive_antenna_gain_dbi=3,
               receive_system_loss_db=.5, receiver_sensitivity_dbm=-125)

def screen(rx):
    return screen_radio_path(TX, rx, 12, 2, 869.618, PROFILE, PROFILE,
                             0, .6, network_assumptions_available=True,
                             budget=create_terrain_work_budget())

def main():
    config = EngineConfig.from_env()
    assert config.mode == 'full' and os.environ.get('RF_CRC_SITE_AREA') == '1'
    engine = FullCRC(config.terrain, config.step_m)
    for name, bounds, n in [('local', (51.48,-1.92,51.65,-1.63), 11),
                            ('boundary', (50.76,-3.08,52.38,-.48), 11)]:
        start = time.monotonic()
        area = engine.area(TX, bounds, n, n)
        key = (config, TX, 12, 2, 869.618)
        cached = (key, {(lat,lon): r for lat,lon,r in area.rows})
        valid = missing = excluded = 0
        max_db = 0.
        for lat, lon, r in area.rows:
            rx = (lat,lon)
            point = engine.point(TX, rx)
            assert (r.loss_db is None) == (point.loss_db is None), (name,rx,r,point)
            if point.status == -1:
                excluded += 1
                continue
            if point.loss_db is not None:
                valid += 1
                max_db = max(max_db, abs(point.loss_db-r.loss_db))
                assert max_db <= .001, (name,rx,max_db)
            else:
                missing += 1
            os.environ['RF_CRC_SITE_FAST_AREA'] = '0'
            with native_site_scope():
                reference = screen(rx)
            os.environ['RF_CRC_SITE_FAST_AREA'] = '1'
            with native_site_scope(), native_area_results(cached):
                fast = screen(rx)
            assert reference['state'] == fast['state'], (name,rx,reference,fast)
            if point.loss_db is None:
                assert fast['state'] != 'pass' and fast['basic_transmission_loss_db'] is None
                assert fast['terrain_failure_reason'] is not None
            else:
                assert abs(fast['basic_transmission_loss_db']-reference['basic_transmission_loss_db']) <= .001
                for direction, row in reference['directional_results'].items():
                    assert math.isclose(row['link_margin_db'], fast['directional_results'][direction]['link_margin_db'], abs_tol=.001)
                if r.status == 0:
                    assert fast['geometric_los'] is None
                    assert fast['fresnel_clearance_status'] == 'unassessed'
        assert valid > 0
        if name == 'boundary':
            assert missing > 0, 'Boundary fixture must exercise missing terrain'
        print(json.dumps(dict(case=name, valid=valid, missing=missing, excluded=excluded,
                              area_status=area.status, max_cross_db=max_db,
                              seconds=time.monotonic()-start, passed=True)), flush=True)

if __name__ == '__main__':
    main()
