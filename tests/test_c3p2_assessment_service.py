"""Contract tests for C3-P2 service and its injectable orchestration boundary."""
import sqlite3
from pathlib import Path
import pytest

import stage_c3_assessment_service as service
from stage_c3_pipeline import run as run_pipeline


def test_service_no_flask_import():
    source = Path(service.__file__).read_text()
    assert 'import app' not in source
    assert 'from app import' not in source


def test_service_rejects_missing_callbacks_before_opening_database(tmp_path):
    with pytest.raises(ValueError, match='dependencies'):
        service.assess_fixed_pool({}, tmp_path / 'missing.sqlite',
            validate_assessment_request=None, open_terrain=lambda _: None,
            terrain_directory=lambda: None, assess_coverage=lambda *a, **k: None)


def test_service_uses_injected_callbacks_and_read_only_database(tmp_path, monkeypatch):
    db_path = tmp_path / 'fixture.sqlite'
    with sqlite3.connect(db_path) as db:
        db.execute('CREATE TABLE repeaters (public_key TEXT, name TEXT, lat REAL, lon REAL)')
        db.execute('CREATE TABLE observations (id INTEGER PRIMARY KEY, kind TEXT, ts TEXT, lat REAL, lon REAL, rssi REAL, snr REAL, payload_hex TEXT, node_id TEXT, session_id INTEGER)')
    bounds = {'south': 51.5, 'north': 51.6, 'west': -1.8, 'east': -1.7}
    monkeypatch.setattr(service, 'validate_plan_request', lambda _, **kwargs: {'area':bounds, 'area_km2':75.0, 'max_radius_km':5})
    monkeypatch.setattr(service, 'collect_planning_evidence', lambda *a, **k: {'targets':[]})
    monkeypatch.setattr(service, '_valid_directory_positions', lambda *a: [])
    monkeypatch.setattr(service, 'propose_candidate_pool', lambda *a, **k: {
        'candidate_pool':[{'id':'A','lat':51.55,'lon':-1.75}]})
    monkeypatch.setattr(service, 'assign_evidence_weights', lambda *a: ({(0,0):1.0}, {'target_count':0}))
    class Dataset:
        closed = False
        def close(self): self.closed = True
    dataset = Dataset()
    calls = []
    def assess(request, **kwargs):
        calls.append(request)
        return {'status':'available', 'computation_limits':{'status':'not_reached'},
                'cells':[{'cell_id':(0,0),'area_m2':1000000,
                          'existing_state':'unknown','proposed_local_state':'pass'}]}
    captured = {}
    result = service.assess_fixed_pool(
        {'planning':{},'assessment':{}}, db_path,
        validate_assessment_request=lambda _: {'boundary':bounds, 'proposed_repeater':{}},
        open_terrain=lambda _: ([dataset],'available',None),
        terrain_directory=lambda:tmp_path, assess_coverage=assess,
        pool_size=1, heights=(8,), max_height_m=8,
        evaluation_sink=lambda options,weights: captured.update(options=options, weights=weights))
    assert result['assessed_complete_options'] == 1
    assert result['optimization']['selected'][0]['site_id'] == 'A'
    assert calls[0]['cell_size_m'] == 1000
    assert calls[0]['proposed_repeater']['antenna_height_m'] == 8
    assert dataset.closed
    assert captured['weights'] == {(0,0):1.0}


def test_pipeline_accepts_injected_assessment_runner():
    def fake(config, db, *, evaluation_sink, **kwargs):
        evaluation_sink([], {})
        return {'candidate_pool':[], 'optimization':{'selected':[]},
                'assessed_complete_options':0,'incomplete':[],'skipped':[],
                'terrain_work_units_consumed':0,'elapsed_seconds':0,
                'evidence_diagnostics':{}}
    report = run_pipeline({'planning':{}}, 'unused', assessment_runner=fake)
    assert report['recommendations'] == []
    assert report['status'] == 'experimental_only'
