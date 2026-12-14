"""C3 planner API validation, injection, and failure containment."""
from flask import Flask
import pytest
from stage_c3_planner_endpoint import register_c3_planner, _busy


def _setup(runner=None):
    app = Flask(__name__)
    app.testing = True
    calls = []
    def validator(document):
        return dict(document)
    def test_runner(body, database, **kwargs):
        calls.append((body, database, kwargs))
        return {'recommendations': [], 'status': 'modelled'}
    register_c3_planner(app, database_path='/tmp/unused.sqlite',
        validate_assessment=validator,
        open_terrain=lambda x: None, terrain_directory=lambda: None,
        assess_coverage=lambda *a, **kw: None, runner=runner or test_runner)
    return app.test_client(), calls


def test_invalid_body_never_runs_planner():
    client, calls = _setup()
    assert client.post('/api/lab/plan/c3', json={}).status_code == 400
    assert client.post('/api/lab/plan/c3', data='x').status_code == 415
    assert not calls


def test_bounded_execution_forwards_injected_service(monkeypatch):
    from stage_c3_planner_endpoint import _validate
    monkeypatch.setattr('stage_c3_planner_endpoint._validate', lambda body, va: body)
    client, calls = _setup()
    r = client.post('/api/lab/plan/c3', json={'planning': {'candidate_height_m': 12}, 'assessment': {}})
    assert r.status_code == 200
    assert len(calls) == 1
    params = calls[0][2]
    assert params['pool_size'] * len(params['heights']) == 30
    assert params['heights'] == (3, 5, 8, 10, 12)
    assert params['total_seconds'] == 30
    assert params['total_work'] == 2000000
    assert params['with_backhaul'] is False
    assert callable(params['assessment_runner'])
    assert r.json['backhaul_assessment'] == 'not_assessed_in_web_request'


def test_busy_rejected_without_invocation(monkeypatch):
    monkeypatch.setattr('stage_c3_planner_endpoint._validate', lambda body, va: body)
    client, calls = _setup()
    assert _busy.acquire(blocking=False)
    try:
        r = client.post('/api/lab/plan/c3', json={'planning': {'candidate_height_m': 12}, 'assessment': {}})
        assert r.status_code == 429
        assert calls == []
    finally:
        _busy.release()


def test_planning_error_does_not_leak_traceback(monkeypatch):
    monkeypatch.setattr('stage_c3_planner_endpoint._validate', lambda body, va: body)
    def explode(*args, **kwargs):
        raise ValueError('RF grid mismatch')
    client, _ = _setup(runner=explode)
    result = client.post('/api/lab/plan/c3', json={'planning': {'candidate_height_m': 12}, 'assessment': {}})
    assert result.status_code == 422
    assert 'Traceback' not in result.get_data(as_text=True)
