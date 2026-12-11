"""C3-P2: dependency-injected, bounded fixed-pool RF assessment service.

No Flask application imports, routes, writes, or implicit /data access.
Callbacks must implement the existing application assessment contracts.
"""
from contextlib import closing, ExitStack
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import math
import os
import sqlite3
import time
from pathlib import Path

from coverage_screening import create_terrain_work_budget
from coverage_grid import generate_coverage_grid
from repeater_planner import (validate_plan_request, collect_planning_evidence,
                              _valid_directory_positions, MAX_PLANNING_ROWS)
from stage_c3_current_evidence import load_bounded_observations, filter_current_evidence  # C3R1_CURRENT_EVIDENCE
from stage_c3_candidate_pool import propose_candidate_pool
from stage_b_evidence_weights import assign_evidence_weights
from stage_c3_fixed_optimizer import choose_installations
from stage_c3_screening_policy import target_screening_cells, screening_policy_name


class _RequestProfileCache(dict):
    """Bounded ground-profile reuse across options, never across requests."""
    def __init__(self):
        super().__init__()
        self.sample_count = 0


def assess_fixed_pool(config, db_path, *, validate_assessment_request, open_terrain,
                      terrain_directory, assess_coverage, pool_size=12,
                      heights=(3, 5, 8, 12, 15), max_height_m=15,
                      per_option_work=800000, total_work=8000000,
                      total_seconds=300, evaluation_sink=None):
    """Run one fixed-pool assessment with explicitly supplied RF/terrain callbacks.

    No filesystem mutation; db_path is opened read-only. Callers must supply
    bounded inputs and ensure their callbacks honour budgets/deadlines.
    """
    if not all(callable(x) for x in (validate_assessment_request, open_terrain,
                                    terrain_directory, assess_coverage)):
        raise ValueError('assessment dependencies must be callable')
    db_path = Path(db_path)
    if not 1 <= pool_size <= 20 or not 1 <= len(heights) <= 10 or len(set(heights)) != len(heights):
        raise ValueError('invalid pool size or heights')
    if any(type(h) not in (int, float) or h <= 0 or h > 1000 for h in heights):
        raise ValueError('invalid height')
    if per_option_work <= 0 or total_work <= 0 or total_seconds <= 0:
        raise ValueError('invalid computation budget')
    planning = validate_plan_request(config['planning'], max_area_km2=10000, max_side_km=120)
    settings = validate_assessment_request(config['assessment'])
    if settings['boundary'] != planning['area']:
        raise ValueError('planning and assessment boundaries differ')
    # Preserve exact 1 km screening where practical. On larger extents,
    # bound the common comparison grid to the engine's 1000-cell hard cap.
    # Selected-site inspection remains an independent fine 1 km assessment.
    # Use a conservative target to allow partial edge cells and projection rounding.
    approx_area_km2 = planning['area_km2']
    target_cells = target_screening_cells(approx_area_km2)
    resolution = max(1000, int(math.ceil(math.sqrt(approx_area_km2 / target_cells))) * 1000)
    while True:
        try:
            grid_probe = generate_coverage_grid(settings['boundary'], resolution,
                                                max_cells=1000, include_geometry=False)
            break
        except ValueError as error:
            if 'cell' not in str(error).lower() or resolution >= 15000:
                raise
            resolution += 1000
    settings = dict(settings, cell_size_m=resolution)
    screening_cell_count = len(grid_probe["cells"])
    bounds = planning['area']
    with closing(sqlite3.connect(f'file:{db_path.resolve()}?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        directory = [dict(r) for r in db.execute('SELECT public_key,name,lat,lon FROM repeaters ORDER BY name,public_key LIMIT 10001')]
        if len(directory) > 10000:
            raise ValueError('directory scan cap reached')
        observations, sampling = load_bounded_observations(db, bounds, MAX_PLANNING_ROWS)
    current_rows, current_diagnostics = filter_current_evidence(observations, bounds)
    evidence = collect_planning_evidence(current_rows, directory, bounds)
    # Track-only cells are not proof of missing packet reception, especially
    # when the survey has been sampled. Do not reward them in ranking.
    evidence = dict(evidence, targets=[t for t in evidence['targets']
                                      if t.get('category') != 'uncertain_survey'])
    repeaters = _valid_directory_positions(directory, bounds, planning['max_radius_km'])
    fixed_pool = propose_candidate_pool(planning, evidence['targets'], repeaters, pool_size=pool_size)['candidate_pool']
    options, incomplete, skipped = [], [], []
    spent = 0
    start = time.monotonic()
    profile_cache = (_RequestProfileCache()
                     if os.environ.get("RF_C3_PROFILE_CACHE") == "1" else None)
    reference = None
    reference_cells = None
    parallel = os.environ.get("RF_C3_WORKERS") == "2"
    with ExitStack() as stack:
        lanes = []
        for lane in range(2 if parallel else 1):
            datasets, terrain_status, terrain_warning = open_terrain(terrain_directory())
            for ds in datasets:
                stack.callback(ds.close)
            cache = profile_cache if lane == 0 else (
                _RequestProfileCache() if profile_cache is not None else None)
            lanes.append((datasets, terrain_status, terrain_warning, cache))
        executor = stack.enter_context(ThreadPoolExecutor(max_workers=2)) if parallel else None

        def evaluate(site, height, cap, deadline, lane):
            datasets, terrain_status, terrain_warning, cache = lanes[lane]
            request = deepcopy(settings)
            request['proposed_repeater']['coordinates'] = [site['lat'], site['lon']]
            request['proposed_repeater']['antenna_height_m'] = height
            request['max_path_evaluations'] = 10000
            budget = create_terrain_work_budget(maximum=cap)
            if cache is not None:
                budget.c3_profile_cache = cache
            result = assess_coverage(
                request, directory_rows=directory, datasets=datasets,
                terrain_status=terrain_status, terrain_warning=terrain_warning,
                budget=budget, deadline=deadline, existing_state_cache={})
            return result, cap - budget.remaining

        def assessments():
            nonlocal spent
            for height in sorted(heights, reverse=True):
                index = 0
                while index < len(fixed_pool):
                    site = fixed_pool[index]
                    remaining = total_work - spent
                    seconds = total_seconds - (time.monotonic() - start)
                    if remaining <= 0 or seconds <= 0:
                        skipped.append({'site_id':site['id'],'height_m':height,'reason':'total_budget_exhausted'})
                        index += 1
                        continue
                    # Reserve two full caps before dispatch; neither worker can
                    # consume the other's allowance. Near deadlines or the tail
                    # of the budget, retain sequential admission.
                    if (executor is not None and index + 1 < len(fixed_pool)
                            and remaining >= 2 * per_option_work and seconds >= 10):
                        pair = fixed_pool[index:index+2]
                        deadline = time.monotonic() + 10
                        futures = [executor.submit(evaluate, item, height,
                                   per_option_work, deadline, (index+j)%2)
                                   for j, item in enumerate(pair)]
                        for item, future in zip(pair, futures):
                            result, used = future.result()
                            spent += used
                            yield item, height, result
                        index += 2
                    else:
                        cap = min(per_option_work, remaining)
                        result, used = evaluate(site, height, cap,
                            time.monotonic()+min(seconds,10), index%len(lanes))
                        spent += used
                        yield site, height, result
                        index += 1

        for site, height, result in assessments():
            cells = result.get('cells')
            complete = (result.get('status') == 'available' and
                        (result.get('computation_limits') or {}).get('status') == 'not_reached' and
                        isinstance(cells,list) and bool(cells))
            if not complete:
                incomplete.append({'site_id':site['id'],'height_m':height,
                                   'status':result.get('status'),
                                   'computation_limits':result.get('computation_limits')})
                continue
            mapping = {}
            for cell in cells:
                cid = cell['cell_id']
                if cid in mapping:
                    raise ValueError('duplicate RF cell ID')
                mapping[cid] = [cell['area_m2'],cell['proposed_local_state']]
            baseline = {c['cell_id']:(c['area_m2'],c['existing_state']) for c in cells}
            if reference is None:
                reference, reference_cells = baseline, cells
            elif reference != baseline:
                raise ValueError('RF grid or existing network scenario differs between heights or sites')
            options.append({'site_id':site['id'],'lat':site['lat'],'lon':site['lon'],
                            'height_m':height,'cells':mapping})
    weights, diagnostics = assign_evidence_weights(reference_cells or [], evidence['targets'])
    if evaluation_sink is not None:
        if not callable(evaluation_sink):
            raise ValueError("evaluation_sink must be callable")
        evaluation_sink(options, weights)
    optimized = choose_installations(options, weights, max_height_m=max_height_m) if options else {
        'status':'no_complete_options', 'selected':[], 'total_distinct_modelled_area_m2':0,
        'total_weighted_area_m2_equivalent':0}
    return {'experiment':'C3-L fixed-pool height-aware 1km RF optimisation',
            'status':'experimental_only', 'candidate_pool':fixed_pool,
            'heights_m':list(heights), 'max_height_m':max_height_m,
            'assessed_complete_options':len(options),'incomplete':incomplete,
            'skipped':skipped,'terrain_work_units_consumed':spent,
            'elapsed_seconds':round(time.monotonic()-start,3),
            'screening_cell_size_m':resolution,
            'screening_grid_cell_count':screening_cell_count,
            'screening_grid_target_cells':target_cells,
            'screening_grid_policy':screening_policy_name(approx_area_km2),
            'evidence_diagnostics':diagnostics,'observation_sampling':sampling,
            'current_evidence':current_diagnostics,'optimization':optimized,
            'limitations':['Historical rows are never proof of current weak reception; recent evidence needs independent repeated sessions.',
                           'Spatial and historical sampling is incomplete when observation cap is reached.',
                           'No backhaul-based selection; assess chosen sites separately with C3-H2.',
                           'No verified live repeater activity, RF reception or network connectivity.',
                           'Wide-area initial ranking uses budget-aware coarse RF screening; numerical results depend on grid resolution. Selected-site inspection is separate at 1 km.',
                           'Heuristic priority weights are not reception probabilities.',
                           'Greedy selection is not a globally optimal combination.',
                           'Incomplete options are excluded; total budgets can bias results.',
                           'Installation access, permissions and practical mast feasibility are not assessed.']}
