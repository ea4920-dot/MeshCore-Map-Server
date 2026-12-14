import json
import sqlite3
from pathlib import Path

from c3i_synthetic_validation import prepare_fixture, route_payload, summarize
from wardriving.protocol import build_index, classify
from planning.repeater_planner import summarize_observed_repeaters, validate_plan_request


def test_synthetic_route_payload_is_real_parser_compatible():
    keys = ['11'*32, '22'*32, '33'*32]
    idx = build_index([{'public_key': key} for key in keys])
    for key in keys:
        result = classify(route_payload(key), idx)
        assert result['repeater_key'] == key
        assert result['evidence'] == 'likely'


def test_fixture_generates_repeated_limited_and_directory_only(tmp_path):
    from scripts.create_synthetic_wardrive import create
    source = tmp_path / 'source.sqlite'
    create(source)
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'planning':{'area':{'south':51.53,'north':51.60,'west':-1.88,'east':-1.66}}}))
    target = tmp_path / 'fixture.sqlite'
    out_config = tmp_path / 'config-output.json'
    keys = prepare_fixture(source, target, config, out_config)
    assert json.loads(out_config.read_text())['planning']['rf_configuration']['existing_repeaters'].keys() == set(keys)
    with sqlite3.connect(target) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(r) for r in db.execute('SELECT kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id FROM observations')]
        directory = [dict(r) for r in db.execute('SELECT public_key,name,lat,lon FROM repeaters')]
    result = summarize_observed_repeaters(rows, directory, {'south':51.53,'north':51.60,'west':-1.88,'east':-1.66})
    by_key = {r['public_key']:r for r in result['repeaters']}
    assert by_key[keys[1]]['survey_sessions'] == 3
    assert by_key[keys[0]]['unique_last_hop_observations'] == 1
    assert keys[2] not in by_key
    assert sum(r['payload_hex'] is not None for r in rows if r['kind']=='packet') == 4


def test_summary_never_verifies_connectivity():
    sample = {'comparison':{'experimental_pool':{'sites':[{'id':'a','paths':[
        {'terrain_status':'terrain_clear','fresnel_status':'sufficient_fresnel_clearance',
         'repeater_evidence_tier':'repeated_probabilistic_last_hop_evidence',
         'rf_diagnostics':{'status':'available'}}]}]}}}
    result = summarize(sample)['comparison']['experimental_pool'][0]
    assert result['rf_calculated'] == 1
    assert result['verified_connections'] == 0
    assert result['backhaul_state'] == 'unknown_unverified'
