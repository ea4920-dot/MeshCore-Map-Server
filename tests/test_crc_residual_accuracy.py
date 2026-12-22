from stage_c3_assessment_service import calibrate_existing_profiles
from rf_link_budget import free_space_path_loss_db
from location_lab import distance_km
from datetime import datetime, timezone


def test_calibration_bounded_and_ambiguous_excluded(monkeypatch):
    import stage_c3_assessment_service as service
    key='a'*64
    directory=[dict(public_key=key,lat=51.5,lon=-1.8)]
    profile=dict(transmit_power_dbm=22,transmit_antenna_gain_dbi=3,receive_antenna_gain_dbi=3,transmit_system_loss_db=.5,receive_system_loss_db=.5,receiver_sensitivity_dbm=-125)
    settings=dict(receiver_radio_profile=profile,radio_frequency_mhz=869.618)
    bounds=dict(south=51,north=52,west=-2,east=-1)
    monkeypatch.setattr(service.RepeaterMatcher,'classify',lambda self,payload,lat,lon: {'repeater_key':key if payload=='valid' else None})
    rows=[]
    for survey in ('a','b'):
        for i in range(4):
            lat=51.51+i*.005
            rssi=27-free_space_path_loss_db(distance_km(lat,-1.8,51.5,-1.8)*1000,869.618e6)-17.5
            rows.append(dict(kind='packet',survey_id=survey,ts=datetime.fromtimestamp(1000,timezone.utc).isoformat(),lat=lat,lon=-1.8,rssi=rssi,gps_accuracy_m=5,payload_hex='valid'))
    rows.append(dict(rows[0],payload_hex='ambiguous',rssi=-150))
    profiles, report=calibrate_existing_profiles(rows,directory,[key],settings,bounds,now=1000)
    assert report[key]['excess_loss_db']==17.5
    assert report[key]['sample_count']==8
    assert profiles[key]['transmit_system_loss_db']==18
    assert profiles[key]['receive_system_loss_db']==18
    assert profile['transmit_system_loss_db']==.5
    def terrain_loss(rec, lat, lon):
        return free_space_path_loss_db(distance_km(lat,lon,rec['lat'],rec['lon'])*1000,869.618e6)+10
    adjusted, diagnostic = calibrate_existing_profiles(rows,directory,[key],settings,bounds,now=1000,terrain_loss=terrain_loss)
    assert diagnostic[key]['excess_loss_db']==7.5
    assert diagnostic[key]['basis']=='terrain_residual'
    assert adjusted[key]['transmit_system_loss_db']==8
    assert calibrate_existing_profiles(rows,directory,[key],settings,bounds,now=1000,terrain_loss=lambda *a: None)[1][key]['status']=='insufficient_evidence'
    assert calibrate_existing_profiles(rows[:4],directory,[key],settings,bounds,now=1000)[1][key]['status']=='insufficient_evidence'
