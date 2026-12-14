"""Phase 3: request validation / response shaping / Docker module closure."""
from pathlib import Path
import logging

import pytest
from flask import Flask

from stage_c3_planner_response import prepare_public_report, attach_reception_context
from stage_c3_planner_endpoint import register_c3_planner


def test_public_report_strips_experimental_data_and_preserves_scores():
    report = {'experiment': 'internal', 'recommendations': [
        {'rank': 1, 'weighted_marginal_area_m2_equivalent': 12.5}]}
    prepare_public_report(report, area_limit_km2=10000, frequency_mhz=869.618, tx_power_dbm=22)
    assert 'experiment' not in report
    assert report['recommendations'][0]['weighted_marginal_area_m2_equivalent'] == 12.5
    assert report['backhaul_assessment'] == 'not_assessed_in_web_request'
    assert report['resource_policy']['per_option_work_units'] == 120000


def test_context_enrichment_is_advisory_and_preserves_rankings():
    report = {'recommendations': [{'rank': 1, 'site_id': 'A', 'score': 4.5}]}
    def assessor(*args):
        return {'status': 'bounded', 'recommendations': [
            {'evidence_quality': 'limited_recent_survey_evidence',
             'candidate_rf_verified': False}]}
    attach_reception_context(report, database_path='unused', area={},
                             assessor=assessor, logger=logging.getLogger(__name__))
    assert report['recommendations'][0]['score'] == 4.5
    assert report['recommendations'][0]['rank'] == 1
    assert report['reception_context_summary'] == {'status': 'bounded'}


@pytest.mark.parametrize('failure', [OSError('secret path'), ValueError('bad count')])
def test_context_failures_are_unknown_and_do_not_leak(failure):
    report = {'recommendations': [{'rank': 1, 'score': 9.0}]}
    def assessor(*args):
        raise failure
    attach_reception_context(report, database_path='unused', area={},
                             assessor=assessor, logger=logging.getLogger(__name__))
    assert report['recommendations'][0]['score'] == 9.0
    assert report['recommendations'][0]['reception_context']['candidate_rf_verified'] is False
    assert report['reception_context_summary']['status'] == 'unavailable'
    assert str(failure) not in str(report)


def test_endpoint_integration_retains_status_and_budgets(monkeypatch):
    monkeypatch.setattr('stage_c3_planner_endpoint._validate', lambda body, va: body)
    app = Flask(__name__)
    app.testing = True
    def runner(*args, **kwargs):
        assert kwargs['per_option_work'] == 120000
        assert kwargs['total_work'] == 2000000
        return {'experiment': 'internal', 'recommendations': [{'rank': 1, 'score': 42}]}
    register_c3_planner(app, database_path='unused', validate_assessment=lambda x:x,
                        open_terrain=lambda x:None, terrain_directory=lambda:None,
                        assess_coverage=lambda *a,**kw:None, runner=runner,
                        context_assessor=lambda *a: {'status':'ok', 'recommendations':[{'candidate_rf_verified':False}]})
    response=app.test_client().post('/api/lab/plan/c3',json={
        'planning':{'candidate_height_m':12,'area':{'south':51,'north':52,'west':-2,'east':-1}},
        'assessment':{}})
    assert response.status_code==200
    assert response.json['recommendations'][0]['score']==42
    assert response.json['planner_engine']=='C3'
    assert 'experiment' not in response.json


def test_docker_copies_all_new_runtime_modules():
    docker=(Path(__file__).resolve().parents[2]/'Dockerfile').read_text()
    for name in ('planning/policy.py','planning/screening_policy.py',
                 'stage_c3_planner_validation.py','stage_c3_planner_response.py'):
        assert (f'COPY {name} ./planning/' if name.startswith('planning/') else f'COPY {name} .') in docker
