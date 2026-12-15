"""Bounded, read-only C3 planner HTTP adapter.

This module contains no Flask application import. The caller supplies the
existing validation and RF/terrain services. Backhaul is not executed here:
its present CLI implementation has not yet been converted to a bounded service.
"""
from functools import partial
from threading import Lock

from stage_d4_planner_evidence import assess_planner_context

from flask import jsonify, request
from stage_c3_assessment_service import assess_fixed_pool
from stage_c3_pipeline import run as run_pipeline
from stage_c3_planner_policy import (
    planner_work_limits, WEB_TOTAL_SECONDS,
)
from stage_c3_planner_validation import (
    validate_planner_request, MAX_POOL, HEIGHTS, GAINS, MAX_REQUEST_BYTES,
    C3_MAX_AREA_KM2, C3_MAX_SIDE_KM, UK_FREQUENCY_MHZ, UK_TX_POWER_DBM,
    UK_FEEDER_LOSS_DB, UK_RX_SENSITIVITY_DBM,
)
from stage_c3_planner_response import prepare_public_report, attach_reception_context


_busy = Lock()


def _validate(document, validate_assessment):
    """Compatibility wrapper; validation lives in a pure service module."""
    return validate_planner_request(document, validate_assessment)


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
            per_option_work, total_work = planner_work_limits()
            report = runner(
                body, database_path, assessment_runner=service,
                pool_size=MAX_POOL, heights=selected_heights, max_height=selected_heights[-1],
                with_backhaul=False, gains=GAINS, feeder_loss=0.5,
                per_option_work=per_option_work,
                total_work=total_work,
                total_seconds=WEB_TOTAL_SECONDS,
            )
            # Public metadata and advisory D4 context are isolated from HTTP routing.
            prepare_public_report(
                report, area_limit_km2=C3_MAX_AREA_KM2,
                frequency_mhz=UK_FREQUENCY_MHZ, tx_power_dbm=UK_TX_POWER_DBM,
            )
            attach_reception_context(
                report, database_path=database_path,
                area=body['planning'].get('area'), assessor=context_assessor,
                logger=app.logger,
            )
            return jsonify(report)
        except (ValueError, TypeError, KeyError) as error:
            return jsonify(error='Planning assessment unavailable', detail=str(error)), 422
        except Exception:
            app.logger.exception('C3 planner failed')
            return jsonify(error='Planning assessment unavailable'), 503
        finally:
            _busy.release()
