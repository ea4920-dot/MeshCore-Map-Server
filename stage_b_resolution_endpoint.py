"""Opt-in, single-candidate RF resolution diagnostic; no ranking changes."""
from contextlib import closing
import time
from flask import jsonify, request

RESOLUTIONS = (1000, 2000, 3000)


def summarize_resolution_result(result, resolution_m, antenna_height_m):
    """Expose aggregate diagnostics only, never cell geometry or packet rows."""
    limits = result.get('computation_limits') or {}
    counts = (result.get('cell_state_counts') or {}).get('proposed_local') or {}
    status = result.get('status')
    complete = status == 'available' and limits.get('status') == 'not_reached'
    return {
        'resolution_m': resolution_m,
        'antenna_height_m': antenna_height_m,
        'assessment_status': status,
        'computation_limit_status': limits.get('status'),
        'complete': complete,
        'cell_count': result.get('cell_count'),
        'rf_cell_counts': {s: counts.get(s, 0) for s in ('pass', 'fail', 'unknown', 'unassessed')},
        'local_pass_area_m2': result.get('proposed_local_pass_area_m2'),
        'additional_local_area_m2': result.get('definite_modelled_additional_local_area_m2'),
        'candidate_pass_existing_unknown_area_m2': result.get('candidate_pass_existing_unknown_area_m2'),
        'backhaul_state': (result.get('candidate_backhaul') or {}).get('state'),
        'terrain_status': (result.get('terrain_data') or {}).get('status'),
        'terrain_work_units_consumed': result.get('terrain_work_units_consumed'),
        'path_evaluations': result.get('path_evaluations'),
        'reason_counts': result.get('per_reason_diagnostic_counts'),
        'note': 'Individual conditional RF screening. Compare modelled areas, not raw cell counts. Incomplete runs are not comparable; backhaul is not verified.',
    }


def register_stage_b_resolution_endpoint(app, *, validate, assess, open_dem,
                                         dem_directory, connect_readonly,
                                         budget_factory, terrain_units,
                                         deadline_seconds, total_paths):
    if 'stage_b_resolution_diagnostic' in app.view_functions:
        raise RuntimeError('Resolution diagnostic already registered')

    @app.post('/api/lab/stage-b/resolution-diagnostic')
    def stage_b_resolution_diagnostic():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or set(payload) != {'assessment', 'resolution_m'}:
            return jsonify(error='Expected assessment and resolution_m'), 400
        resolution = payload['resolution_m']
        if type(resolution) is not int or resolution not in RESOLUTIONS:
            return jsonify(error='resolution_m must be 1000, 2000 or 3000'), 400
        try:
            settings = validate(payload['assessment'])
            # Validate again with the effective cell size so DEM compatibility
            # and any cell-size-specific validation cannot be bypassed.
            settings = validate(dict(payload['assessment'], cell_size_m=resolution))
            settings = dict(settings, max_path_evaluations=min(settings['max_path_evaluations'], total_paths))
            with closing(connect_readonly()) as connection:
                directory = connection.execute(
                    'SELECT public_key,name,lat,lon FROM repeaters ORDER BY public_key LIMIT 10001'
                ).fetchall()
            if len(directory) > 10000:
                return jsonify(error='Repeater directory scan limit exceeded'), 413
            datasets, terrain_status, terrain_warning = open_dem(dem_directory())
            try:
                result = assess(
                    settings, directory_rows=directory, datasets=datasets,
                    terrain_status=terrain_status, terrain_warning=terrain_warning,
                    budget=budget_factory(maximum=terrain_units),
                    deadline=time.monotonic() + deadline_seconds,
                )
            finally:
                for dataset in datasets:
                    dataset.close()
            return jsonify(summarize_resolution_result(
                result, resolution, settings['proposed_repeater']['antenna_height_m']
            ))
        except (ValueError, TypeError, KeyError) as exc:
            return jsonify(error='Invalid resolution diagnostic request', detail=str(exc)), 400
        except OSError:
            app.logger.exception('Resolution diagnostic terrain unavailable')
            return jsonify(error='Terrain data unavailable'), 503

    return stage_b_resolution_diagnostic
