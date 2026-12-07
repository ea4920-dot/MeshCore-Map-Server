"""Bounded, read-only C3 planner HTTP adapter.

This module contains no Flask application import. The caller supplies the
existing validation and RF/terrain services. Backhaul is not executed here:
its present CLI implementation has not yet been converted to a bounded service.
"""
from functools import partial
from threading import Lock
import sqlite3

from stage_d4_planner_evidence import assess_planner_context

from flask import jsonify, request
from repeater_planner import validate_plan_request
from stage_c3_assessment_service import assess_fixed_pool
from stage_c3_pipeline import run as run_pipeline
from stage_c3_planner_policy import (
    WEB_PER_OPTION_WORK_UNITS, WEB_TOTAL_WORK_UNITS, WEB_TOTAL_SECONDS,
    public_planner_budget,
)


MAX_POOL = 6
HEIGHTS = (3, 5, 8, 10, 12)
GAINS = (3, 6)
MAX_REQUEST_BYTES = 32000
C3_MAX_AREA_KM2 = 10000
C3_MAX_SIDE_KM = 120
UK_FREQUENCY_MHZ = 869.618
UK_TX_POWER_DBM = 22
UK_FEEDER_LOSS_DB = 0.5
UK_RX_SENSITIVITY_DBM = -125
_busy = Lock()


def _validate(document, validate_assessment):
    if not isinstance(document, dict) or set(document) != {'planning', 'assessment'}:
        raise ValueError('planning and assessment JSON objects are required')
    planning = validate_plan_request(document['planning'], max_area_km2=C3_MAX_AREA_KM2, max_side_km=C3_MAX_SIDE_KM)
    assessment = validate_assessment(document['assessment'])
    if assessment['boundary'] != planning['area']:
        raise ValueError('assessment boundary must match the planning area')
    if planning['candidate_height_m'] not in HEIGHTS:
        raise ValueError('maximum installation height must be one of 3, 5, 8, 10 or 12 m')
    if (planning['recommendation_count'] != 5 or planning['grid_size'] != 11 or
        planning['max_radius_km'] != 35 or planning['existing_height_m'] != 10):
        raise ValueError('unsupported planning parameters; use the simplified preset')
    proposed = assessment['proposed_repeater']['radio_profile']
    receiver = assessment['receiver_radio_profile']
    if (assessment['radio_frequency_mhz'] != UK_FREQUENCY_MHZ or
        planning['radio_frequency_mhz'] != UK_FREQUENCY_MHZ or
        proposed['transmit_power_dbm'] != UK_TX_POWER_DBM or
        proposed['transmit_antenna_gain_dbi'] not in GAINS or
        proposed['receive_antenna_gain_dbi'] not in GAINS or
        proposed['transmit_antenna_gain_dbi'] != proposed['receive_antenna_gain_dbi'] or
        proposed['transmit_system_loss_db'] != UK_FEEDER_LOSS_DB or
        proposed['receive_system_loss_db'] != UK_FEEDER_LOSS_DB or
        proposed['receiver_sensitivity_dbm'] != UK_RX_SENSITIVITY_DBM or
        receiver['transmit_power_dbm'] != UK_TX_POWER_DBM or
        receiver['transmit_antenna_gain_dbi'] != 3 or
        receiver['receive_antenna_gain_dbi'] != 3 or
        receiver['transmit_system_loss_db'] != UK_FEEDER_LOSS_DB or
        receiver['receive_system_loss_db'] != UK_FEEDER_LOSS_DB or
        receiver['receiver_sensitivity_dbm'] != UK_RX_SENSITIVITY_DBM or
        assessment['receiver_antenna_height_m'] != 2):
        raise ValueError('radio settings do not match the fixed UK planning preset')
    # The engine uses a common 1 km grid. Do not accept requests purporting
    # to set arbitrary computation sizes or radio configurations.
    return {'planning': document['planning'], 'assessment': document['assessment']}


def register_c3_planner(app, *, database_path, validate_assessment,
                        open_terrain, terrain_directory, assess_coverage,
                        runner=run_pipeline, context_assessor=assess_planner_context):
    """Register the sole new planning API, without altering older RF APIs."""
    service = partial(
        assess_fixed_pool,
        validate_assessment_request=validate_assessment,
        open_terrain=open_terrain,
        terrain_directory=terrain_directory,
        assess_coverage=assess_coverage,
    )

    @app.post('/api/lab/plan/c3')
    def c3_plan():
        if request.content_length is not None and request.content_length > MAX_REQUEST_BYTES:
            return jsonify(error='Planning request too large'), 413
        if not request.is_json:
            return jsonify(error='JSON request required'), 415
        try:
            body = _validate(request.get_json(), validate_assessment)
        except (ValueError, TypeError, KeyError) as error:
            return jsonify(error='Invalid planning inputs', detail=str(error)), 400
        if not _busy.acquire(blocking=False):
            return jsonify(error='Planner busy', detail='Another assessment is running; try again.'), 429
        try:
            selected_heights = tuple(height for height in HEIGHTS if height <= body['planning']['candidate_height_m'])
            report = runner(
                body, database_path, assessment_runner=service,
                pool_size=MAX_POOL, heights=selected_heights, max_height=selected_heights[-1],
                with_backhaul=False, gains=GAINS, feeder_loss=0.5,
                per_option_work=WEB_PER_OPTION_WORK_UNITS,
                total_work=WEB_TOTAL_WORK_UNITS,
                total_seconds=WEB_TOTAL_SECONDS,
            )
            # The engine returns only summaries, never raw packet observations.
            report.pop('experiment', None)
            report['status'] = 'modelled_not_verified'
            report['planner_engine'] = 'C3'
            report['backhaul_assessment'] = 'not_assessed_in_web_request'
            report['recommendation_status'] = 'modelled_not_verified'
            report['area_limit_km2'] = C3_MAX_AREA_KM2
            report['resource_policy'] = public_planner_budget()
            report['uk_radio_preset'] = {'frequency_mhz': UK_FREQUENCY_MHZ, 'conducted_tx_power_dbm_assumed': UK_TX_POWER_DBM}
            # D4 annotations are advisory only. The C3 ranking and RF scores
            # are already final; no evidence values feed back into the runner.
            try:
                context = context_assessor(
                    database_path, body['planning']['area'], report['recommendations'])
                annotations = context.pop('recommendations')
                if len(annotations) != len(report['recommendations']):
                    raise ValueError('D4 annotation count mismatch')
                for site, annotation in zip(report['recommendations'], annotations):
                    site['reception_context'] = annotation
                report['reception_context_summary'] = context
            except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
                # Do not make planning unavailable when optional evidence cannot
                # be read; also never imply the absence of reception.
                app.logger.warning('D4 contextual reception evidence unavailable', exc_info=True)
                report['reception_context_summary'] = {
                    'status': 'unavailable',
                    'limitations': ['Contextual reception evidence could not be assessed; no inference of RF absence.'],
                }
                for site in report['recommendations']:
                    site['reception_context'] = {
                        'evidence_quality': 'unavailable',
                        'reason': 'contextual_evidence_unavailable',
                        'candidate_rf_verified': False,
                    }
            return jsonify(report)
        except (ValueError, TypeError, KeyError) as error:
            return jsonify(error='Planning assessment unavailable', detail=str(error)), 422
        except Exception:
            app.logger.exception('C3 planner failed')
            return jsonify(error='Planning assessment unavailable'), 503
        finally:
            _busy.release()
