"""Stage B3 experimental Flask route registration.

Uses the existing DB and coverage engine; never exposes packet observations.
Register explicitly from app.py after the app and its helpers are defined.
"""
from contextlib import closing
import math
import time

from flask import jsonify, request
from planning.repeater_planner import (
    MAX_PLANNING_ROWS, PlanningLimitError, validate_plan_request,
    collect_planning_evidence, _valid_directory_positions,
)
from planning.area_search_assessment import assess_explored_locations
from network.planning_evidence import summarize_evidence_provenance


def register_stage_b_search(app, *, connect_readonly, validate_coverage_assessment_request,
                            run_coverage_assessment, open_dem, dem_directory,
                            create_terrain_work_budget, terrain_work_units,
                            time_limit_seconds, max_total_paths):
    """Register opt-in endpoint. Dependencies injected from existing application."""
    if 'stage_b_explore' in app.view_functions:
        raise RuntimeError('Stage B3 endpoint already registered')

    @app.post('/api/lab/stage-b/explore')
    def stage_b_explore():
        document = request.get_json(silent=True)
        if not isinstance(document, dict) or not {'planning', 'assessment'} <= set(document) or set(document) - {'planning', 'assessment', 'verification_mode'}:
            return jsonify(error='Expected planning and assessment objects'), 400
        try:
            planning = validate_plan_request(document['planning'])
            assessment = validate_coverage_assessment_request(document['assessment'])
            if assessment['boundary'] != planning['area']:
                raise ValueError('Assessment boundary must equal the planning area')
            proposed = assessment['proposed_repeater']
            fine_mode = document.get('verification_mode', 'preliminary') == 'fine_1km'
            if document.get('verification_mode', 'preliminary') not in ('preliminary', 'fine_1km'):
                raise ValueError('Unsupported verification mode')
            # Stage B3 exploration uses a declared coarse screening grid.
            # Never silently present its areas as full-resolution estimates.
            requested_cell_size_m = assessment.get('cell_size_m', 1000)
            screening_cell_size_m = 1000 if fine_mode else max(requested_cell_size_m, 3000)
            assessment = dict(assessment, cell_size_m=screening_cell_size_m)
            count = planning['recommendation_count']
            if not 1 <= count <= 5:
                raise ValueError('Experimental search requires 1 to 5 recommendations')
            # Scan is bounded and identical in shape to the existing planner scan.
            with closing(connect_readonly()) as connection:
                directory_rows = connection.execute(
                    'SELECT public_key,name,lat,lon FROM repeaters ORDER BY name,public_key LIMIT 10001'
                ).fetchall()
                observations = connection.execute(
                    '''SELECT kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id
                       FROM (SELECT id,kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id
                             FROM observations
                     WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?
                     ORDER BY id DESC LIMIT ?)
                       ORDER BY id ASC''',
                    (planning['area']['south'], planning['area']['north'],
                     planning['area']['west'], planning['area']['east'], MAX_PLANNING_ROWS + 1),
                ).fetchall()
            if len(directory_rows) > 10000:
                raise PlanningLimitError('Repeater directory scan limit exceeded')
            capped = len(observations) > MAX_PLANNING_ROWS
            rows = [dict(row) for row in observations[:MAX_PLANNING_ROWS]]
            directory = [dict(row) for row in directory_rows]
            evidence = collect_planning_evidence(rows, directory, planning['area'])
            repeaters = _valid_directory_positions(directory, planning['area'], planning['max_radius_km'])
            # A shortlist of five has a shared overall cap but separate per-site
            # budgets, preventing the first site from consuming the others' work.
            per_site_work = max(1, terrain_work_units // count)
            per_site_paths = max(1, min(assessment['max_path_evaluations'], max_total_paths // count))
            deadline = time.monotonic() + time_limit_seconds
            datasets, terrain_status, terrain_warning = open_dem(dem_directory())
            try:
                # Reuse the existing baseline cache; budgets are independent per
                # candidate while the monotonic deadline is global.
                existing_cache = {}
                def assess_one(candidate_request, **_unused):
                    return run_coverage_assessment(
                        candidate_request, directory_rows=directory_rows,
                        datasets=datasets, terrain_status=terrain_status,
                        terrain_warning=terrain_warning,
                        budget=create_terrain_work_budget(maximum=terrain_work_units if fine_mode else per_site_work),
                        deadline=(time.monotonic() + time_limit_seconds) if fine_mode else deadline,
                        existing_state_cache=existing_cache,
                    )
                result = assess_explored_locations(
                    planning, evidence['targets'], repeaters,
                    assessment, assess_one,
                    antenna_height_m=proposed['antenna_height_m'],
                    radio_profile=proposed['radio_profile'], count=count,
                    per_candidate_path_limit=(assessment['max_path_evaluations'] if fine_mode else per_site_paths),
                )
            finally:
                for dataset in datasets:
                    dataset.close()
            # Do not expose raw packet rows or cell geometry; shortlist coordinates
            # and aggregate diagnostics are suitable for the existing map.
            result['survey'] = {
                'packet_reception_count': evidence['survey']['packet_reception_count'],
                'observation_scan_capped': capped,
                'weak_reception_cells': evidence['survey']['weak_reception_cells'],
                'surveyed_uncertain_cells': evidence['survey']['surveyed_uncertain_cells'],
            }
            result['evidence_provenance'] = summarize_evidence_provenance(
                evidence['targets'], evidence['survey'], observation_scan_capped=capped,
            )
            result['limits'] = {'per_candidate_path_limit': assessment['max_path_evaluations'] if fine_mode else per_site_paths,
                                'per_candidate_terrain_work_units': terrain_work_units if fine_mode else per_site_work,
                                'shared_deadline_seconds': None if fine_mode else time_limit_seconds,
                                'per_candidate_deadline_seconds': time_limit_seconds if fine_mode else None,
                                'verification_mode': 'fine_1km' if fine_mode else 'preliminary',
                                'requested_cell_size_m': requested_cell_size_m,
                                'screening_cell_size_m': screening_cell_size_m,
                                'screening_resolution_coarsened': screening_cell_size_m != requested_cell_size_m}
            result['note'] += ' Existing repeaters are active only if explicitly supplied in the assessment scenario.'
            return jsonify(result)
        except PlanningLimitError as error:
            return jsonify(error='Stage B3 planning limit exceeded', detail=str(error)), 413
        except (ValueError, TypeError, KeyError) as error:
            return jsonify(error='Invalid Stage B3 request', detail=str(error)), 400
        except OSError:
            app.logger.exception('Stage B3 terrain unavailable')
            return jsonify(error='Terrain data unavailable'), 503

    return stage_b_explore
