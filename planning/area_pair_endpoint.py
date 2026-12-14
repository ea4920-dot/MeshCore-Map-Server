"""Optional, bounded same-assumption comparison of two proposed repeater sites."""
from contextlib import closing
import time


from planning.area_pair_comparison import compare_candidate_assessments


def compare_pair(document, *, validate, assess, open_dem, dem_directory,
                 connect_readonly, budget_factory, terrain_units, deadline_seconds,
                 total_paths):
    """Validate once, execute both sites with equal limits and shared baseline cache."""
    if not isinstance(document, dict) or set(document) != {'assessment', 'original', 'explored'}:
        raise ValueError('Expected assessment, original and explored objects')
    base = document['assessment']
    if not isinstance(base, dict) or 'proposed_repeater' in base:
        raise ValueError('assessment must contain shared settings only')
    proposed = {}
    for name in ('original', 'explored'):
        if not isinstance(document[name], dict):
            raise ValueError(name + ' must be a proposed repeater object')
        raw = dict(base, proposed_repeater=document[name])
        proposed[name] = validate(raw)
    # Normalised values must agree in every field except proposed repeater.
    left = {k: v for k, v in proposed['original'].items() if k != 'proposed_repeater'}
    right = {k: v for k, v in proposed['explored'].items() if k != 'proposed_repeater'}
    if left != right:
        raise ValueError('Candidates must share identical validated assumptions')
    per_site_paths = min(left['max_path_evaluations'], total_paths // 2)
    if per_site_paths < 1:
        raise ValueError('Insufficient path budget')
    for item in proposed.values():
        item['max_path_evaluations'] = per_site_paths
    per_site_work = max(1, terrain_units // 2)
    deadline = time.monotonic() + deadline_seconds
    with closing(connect_readonly()) as connection:
        directory = connection.execute(
            'SELECT public_key,name,lat,lon FROM repeaters ORDER BY public_key LIMIT 10001'
        ).fetchall()
    if len(directory) > 10000:
        raise ValueError('Repeater directory limit exceeded')
    datasets, terrain_status, terrain_warning = open_dem(dem_directory())
    cache = {}
    try:
        results = {}
        for name in ('original', 'explored'):
            results[name] = assess(
                proposed[name], directory_rows=directory, datasets=datasets,
                terrain_status=terrain_status, terrain_warning=terrain_warning,
                budget=budget_factory(maximum=per_site_work), deadline=deadline,
                existing_state_cache=cache,
            )
        comparison = compare_candidate_assessments(results['original'], results['explored'])
    finally:
        for dataset in datasets:
            dataset.close()
    # No packet observations or per-cell coordinates returned.
    comparison['limits'] = {'per_candidate_path_limit': per_site_paths,
                            'per_candidate_terrain_work_units': per_site_work,
                            'shared_deadline_seconds': deadline_seconds,
                            'cell_size_m': left['cell_size_m']}
    return comparison


# Flask is imported only when the optional route is registered.
def register_stage_b_pair_endpoint(app, *, validate, assess, open_dem, dem_directory,
                                   connect_readonly, budget_factory, terrain_units,
                                   deadline_seconds, total_paths):
    from flask import jsonify, request
    if 'stage_b_pair_compare' in app.view_functions:
        raise RuntimeError('Pair comparison endpoint already registered')

    @app.post('/api/lab/stage-b/compare-pair')
    def stage_b_pair_compare():
        try:
            return jsonify(compare_pair(
                request.get_json(silent=True), validate=validate, assess=assess,
                open_dem=open_dem, dem_directory=dem_directory,
                connect_readonly=connect_readonly, budget_factory=budget_factory,
                terrain_units=terrain_units, deadline_seconds=deadline_seconds,
                total_paths=total_paths,
            ))
        except (ValueError, TypeError, KeyError) as exc:
            return jsonify(error='Invalid pair comparison request', detail=str(exc)), 400
        except OSError:
            app.logger.exception('Pair comparison terrain failure')
            return jsonify(error='Terrain data unavailable'), 503
