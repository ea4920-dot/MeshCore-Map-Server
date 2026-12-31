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
import re
from statistics import median
from location_lab import distance_km
from repeater_matching import RepeaterMatcher, load_matcher
from rf_link_budget import free_space_path_loss_db
from pathlib import Path

from coverage_screening import create_terrain_work_budget
from coverage_grid import generate_assessment_grid as generate_coverage_grid
from repeater_planner import (validate_plan_request, collect_planning_evidence,
                              _valid_directory_positions, MAX_PLANNING_ROWS)
from stage_c3_current_evidence import load_bounded_observations, filter_current_evidence, _observation_query_source  # C3R1_CURRENT_EVIDENCE
from stage_c3_candidate_pool import propose_candidate_pool
from stage_b_evidence_weights import assign_evidence_weights
from stage_c3_fixed_optimizer import choose_installations
from stage_c3_backhaul_evidence import classify_directory_evidence
from repeater_planner import summarize_observed_repeaters, _parse_time
from stage_c3_current_evidence import _survey_key, CURRENT_DAYS
from stage_c3_screening_policy import target_screening_cells, screening_policy_name


class _RequestProfileCache(dict):
    """Bounded ground-profile reuse across options, never across requests."""
    def __init__(self):
        super().__init__()
        self.sample_count = 0


def network_scenario(observations, directory, nearby, bounds, settings, now=None, matcher=None, limit=None):
    """Bounded recent probabilistic matches; never infer verified connectivity."""
    now = time.time() if now is None else now
    rows = []
    for row in observations:
        stamp = _parse_time(row.get('ts'))
        survey = _survey_key(row)
        if stamp is None or not now-CURRENT_DAYS*86400 <= stamp <= now or survey is None:
            continue
        rows.append(dict(row, session_id=repr(survey)))
    summary = summarize_observed_repeaters(rows, directory, bounds, matcher=matcher, max_repeaters=len(directory))
    classified = classify_directory_evidence(directory, summary)['repeaters']
    supported = {r['public_key']: r for r in classified
                 if r['evidence_tier'] == 'repeated_probabilistic_last_hop_evidence'}
    explicit = settings.get('active_repeater_ids')
    eligible = [r['public_key'] for r in nearby if r['public_key'] in supported
                and re.fullmatch('[0-9a-f]{64}', r['public_key'])
                and (explicit is None or r['public_key'] in explicit)]
    limit = limit or (8 if os.environ.get("RF_PROPAGATION_MODEL") == "crc_p1812" else 5)
    ids = eligible[:limit]
    return ids, {'policy': 'recent_repeated_probabilistic_last_hop',
                 'eligible_count': len(eligible), 'selected_ids': ids,
                 'ambiguous_observations': summary['ambiguous_observations'],
                 'coverage_scope': f'up to {limit} evidence-supported nearby repeaters',
                 'verified_connectivity': False,
                 'selected_repeaters': [{'public_key': k, 'name': supported[k]['name']} for k in ids]}


MAX_NETWORK_PACKETS = 30_000


def heard_repeaters_near(db, directory, bounds, centre, matcher, *, limit):
    """Repeaters heard on repeated drives, nearest to the planned place first.

    Bounds can be the whole terrain, so its middle says nothing about where the
    planned place is, and the directory near that middle can be hundreds long.
    """
    observations, sampling = load_bounded_observations(db, bounds, MAX_NETWORK_PACKETS, packets_only=True)
    nearby = _valid_directory_positions(directory, bounds, 120, centre=centre, limit=None)
    ids, network = network_scenario(observations, directory, nearby, bounds, {}, matcher=matcher, limit=limit)
    return ids, network, sampling


def load_calibration_packets(db, bounds, directory, ids, limit=20000, matcher=None, max_paths=80):
    """Separate bounded packet-only scan, balanced by repeater and survey/bin.

    Decode against the full directory: never resolve a collision by filtering IDs.
    SQLite scan time is bounded by a progress handler on this dedicated connection.
    """
    columns, source, id_col, lat_col, lon_col = _observation_query_source(db)
    if 'survey_id AS survey_id' not in columns or 'NULL AS gps_accuracy_m' in columns:
        return [], {'status': 'missing_metadata', 'scanned': 0}
    matcher = matcher or RepeaterMatcher(directory)
    groups = {key: {} for key in ids}
    deadline = time.monotonic() + 0.5
    scanned = 0
    status = 'complete'
    db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
    try:
        query = (f'SELECT {columns} FROM {source} WHERE {lat_col} BETWEEN ? AND ? '
                 f"AND {lon_col} BETWEEN ? AND ? AND o.kind='packet' "
                 f'AND o.rssi IS NOT NULL AND o.accuracy > 0 AND o.accuracy <= 50 '
                 f'AND s.survey_id IS NOT NULL ORDER BY {id_col} DESC LIMIT ?')
        for raw in db.execute(query, (bounds['south'], bounds['north'], bounds['west'], bounds['east'], limit)):
            scanned += 1
            if time.monotonic() >= deadline:
                status = 'deadline'; break
            row = dict(raw)
            key = matcher.classify(row.get('payload_hex'), row['lat'], row['lon'])['repeater_key']
            if key not in groups or not row.get('survey_id'):
                continue
            stamp = _parse_time(row.get('ts'))
            if stamp is None or not time.time()-CURRENT_DAYS*86400 <= stamp <= time.time():
                continue
            if not -160 <= row['rssi'] <= 0:
                continue
            bucket = (row['survey_id'], math.floor(row['lat']*444), math.floor(row['lon']*444*math.cos(math.radians(row['lat']))))
            if len(groups[key]) < 128 or bucket in groups[key]:
                groups[key].setdefault(bucket, row)
        if scanned >= limit:
            status = 'row_cap'
    except sqlite3.OperationalError as exc:
        if 'interrupted' not in str(exc):
            raise
        status = 'deadline'
    finally:
        db.set_progress_handler(None, 0)
    # Round robin across repeaters; reserve equal shares of the terrain calls.
    rows = []
    quota = max(1, max_paths // max(1, len(ids)))
    for key in ids:
        by_survey = {}
        for row in groups[key].values():
            by_survey.setdefault(row['survey_id'], []).append(row)
        chosen = []
        while by_survey and len(chosen) < quota:
            for survey in list(by_survey):
                chosen.append(by_survey[survey].pop(0))
                if not by_survey[survey]: del by_survey[survey]
                if len(chosen) >= quota: break
        rows.append(chosen)
    balanced = [group[i] for i in range(quota) for group in rows if i < len(group)]
    return balanced, {'status': status, 'scanned': scanned, 'selected': len(balanced)}


def calibrate_existing_profiles(observations, directory, ids, settings, bounds, now=None, terrain_loss=None, matcher=None, max_paths=80):
    """Conservative excess-loss estimate from positive probabilistic receptions.

    Equal weight per survey and 250 m spatial bin; no inference from silence.
    This is a free-space residual, not a fitted terrain propagation model.
    """
    now = time.time() if now is None else now
    receiver = settings.get('receiver_radio_profile') or {}
    profiles = {key: settings.get('existing_radio_profiles', {}).get(key, receiver) for key in ids}
    records = {r['public_key']: r for r in directory if r['public_key'] in ids}
    matcher = matcher or RepeaterMatcher(directory)
    bins = {key: {} for key in ids}
    terrain_cache = {}
    for row in observations:
        if row.get('kind') != 'packet' or not row.get('survey_id'):
            continue
        stamp = _parse_time(row.get('ts'))
        if stamp is None or not now-CURRENT_DAYS*86400 <= stamp <= now:
            continue
        key = matcher.classify(row.get('payload_hex'), row.get('lat'), row.get('lon'))['repeater_key']
        if key not in bins:
            continue
        try:
            lat, lon, rssi, accuracy = (float(row[k]) for k in ('lat','lon','rssi','gps_accuracy_m'))
            if not all(map(math.isfinite, (lat,lon,rssi,accuracy))) or not 0 < accuracy <= 50 or not -160 <= rssi <= 0:
                continue
            if not bounds['south'] <= lat <= bounds['north'] or not bounds['west'] <= lon <= bounds['east']:
                continue
            rec = records[key]
            distance = distance_km(lat, lon, float(rec['lat']), float(rec['lon'])) * 1000
            if not 250 <= distance <= 60000:
                continue
            profile = profiles[key]
            cell = (math.floor(lat*444), math.floor(lon*444*math.cos(math.radians((bounds['south']+bounds['north'])/2))))
            if terrain_loss is None:
                path_loss = free_space_path_loss_db(distance, settings['radio_frequency_mhz']*1e6)
            else:
                cache_key = (key, lat, lon)
                if cache_key not in terrain_cache:
                    if len(terrain_cache) >= max_paths:
                        continue
                    path_loss = terrain_loss(rec, lat, lon)
                    terrain_cache[cache_key] = path_loss
                path_loss = terrain_cache[cache_key]
                if path_loss is None:
                    continue
            predicted = (profile['transmit_power_dbm'] + profile['transmit_antenna_gain_dbi']
                         - profile['transmit_system_loss_db'] + receiver['receive_antenna_gain_dbi']
                         - receiver['receive_system_loss_db'] - path_loss)
            bins[key].setdefault((row['survey_id'], cell), []).append(predicted-rssi)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    report = {}
    for key in ids:
        groups = bins[key]
        surveys = {s for s,c in groups}
        cells = {c for s,c in groups}
        loss = 0.0
        profile = profiles[key]
        applied = len(surveys)>=2 and len(cells)>=4 and len(groups)>=6 and bool(profile)
        raw_residual = None
        residual_mad = None
        if applied:
            survey_residuals = [median([median(v) for (s,c),v in groups.items() if s==survey]) for survey in surveys]
            raw_residual = median(survey_residuals)
            residual_mad = median([abs(v - raw_residual) for v in survey_residuals])
            loss = round(max(0.0, min(30.0, raw_residual)), 2)
            profile = dict(profile)
            # Treat the residual as reciprocal excess loss, not measured antenna gain.
            for field in ('transmit_system_loss_db','receive_system_loss_db'):
                profile[field] = min(200.0, profile[field]+loss)
            profiles[key] = profile
        report[key] = {'status':'estimated' if applied else 'insufficient_evidence', 'excess_loss_db':loss,
                       'raw_median_residual_db': raw_residual, 'survey_residual_mad_db': residual_mad, 'loss_ceiling_db': 30.0,
                       'loss_ceiling_reached': raw_residual is not None and raw_residual >= 30.0,
                       'survey_count':len(surveys), 'spatial_bin_count':len(cells), 'sample_count':sum(map(len,groups.values())), 'basis': 'terrain_residual' if terrain_loss is not None else 'free_space_residual'}
    return profiles, report

def connected_cells(cells, backhaul, weights):
    """Reward modelled gaps and observed weak cells, never unresolved cells alone."""
    return {c['cell_id']: [c['area_m2'], 'pass' if backhaul == 'pass'
            and c['proposed_local_state'] == 'pass'
            and (c['existing_state'] == 'fail' or (c['existing_state'] == 'pass' and weights.get(c['cell_id'], 1) > 1))
            else 'fail'] for c in cells}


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
        matcher = load_matcher(db, directory)
    current_rows, current_diagnostics = filter_current_evidence(observations, bounds)
    evidence = collect_planning_evidence(current_rows, directory, bounds, matcher=matcher)
    # Track-only cells are not proof of missing packet reception, especially
    # when the survey has been sampled. Do not reward them in ranking.
    evidence = dict(evidence, targets=[t for t in evidence['targets']
                                      if t.get('category') != 'uncertain_survey'])
    repeaters = _valid_directory_positions(directory, bounds, planning['max_radius_km'])
    network_mode = os.environ.get('RF_C3_NETWORK_AWARE') == '1'
    network = None
    calibration_work = 0
    calibration_start = time.monotonic()
    if network_mode:
        ids, network = network_scenario(observations, directory, repeaters, bounds, settings, matcher=matcher)
        settings = dict(settings, active_repeater_ids=ids or None,
                        existing_antenna_height_m=planning.get('existing_height_m', 10.0),
                        existing_radio_profiles={key: settings.get('existing_radio_profiles', {}).get(key,
                            settings.get('receiver_radio_profile')) for key in ids}, direction='bidirectional')
        if os.environ.get('RF_PROPAGATION_MODEL') == 'crc_p1812':
            from repeater_planner import _los_analysis
            cap = min(100000, max(1, total_work // 10))
            budget = create_terrain_work_budget(maximum=cap)
            with closing(sqlite3.connect(f'file:{db_path.resolve()}?mode=ro', uri=True)) as calibration_db:
                calibration_db.row_factory = sqlite3.Row
                calibration_rows, network['calibration_sampling'] = load_calibration_packets(calibration_db, bounds, directory, ids, matcher=matcher)
            deadline = min(calibration_start + min(1.5, total_seconds / 10), time.monotonic() + 1.0)
            with ExitStack() as calibration_stack:
                datasets, _, _ = open_terrain(terrain_directory())
                for ds in datasets:
                    calibration_stack.callback(ds.close)
                def terrain_loss(rec, lat, lon):
                    if not budget.check_deadline(deadline):
                        return None
                    result = _los_analysis(datasets, (float(rec['lat']), float(rec['lon'])),
                        (lat, lon), settings['existing_antenna_height_m'],
                        settings['receiver_antenna_height_m'],
                        radio_frequency_mhz=settings['radio_frequency_mhz'],
                        budget=budget, deadline=deadline)
                    return result.get('basic_transmission_loss_db')
                profiles, calibration = calibrate_existing_profiles(calibration_rows, directory, ids, settings, bounds, terrain_loss=terrain_loss, matcher=matcher)
            calibration_work = cap - budget.remaining
        elif os.environ.get('RF_PROPAGATION_MODEL') == 'bullington':
            profiles = settings['existing_radio_profiles']
            calibration = {key: {'status': 'deferred_diffraction_residual', 'excess_loss_db': 0.0} for key in ids}
        else:
            profiles, calibration = calibrate_existing_profiles(observations, directory, ids, settings, bounds, matcher=matcher)
        settings['existing_radio_profiles'] = profiles
        network['coverage_calibration'] = calibration
        network['existing_radio_profiles'] = profiles
        network['calibration_note'] = 'Conservative free-space RSSI residual; positive receptions only; reciprocal excess loss assumed; terrain screening unchanged.'
        if os.environ.get('RF_PROPAGATION_MODEL') == 'crc_p1812':
            network['calibration_note'] = 'Bounded P.1812 RSSI residual; positive receptions only; reciprocal excess loss assumed; insufficient samples remain uncalibrated.'
            network['calibration_work_units'] = calibration_work
        elif os.environ.get('RF_PROPAGATION_MODEL') == 'bullington':
            network['calibration_note'] = 'Free-space calibration disabled to avoid double counting diffraction; terrain-residual calibration pending.'
    fixed_pool = propose_candidate_pool(planning, evidence['targets'], repeaters, pool_size=pool_size)['candidate_pool']
    options, incomplete, skipped = [], [], []
    spent = calibration_work
    start = calibration_start if network_mode and os.environ.get("RF_PROPAGATION_MODEL") == "crc_p1812" else time.monotonic()
    profile_cache = (_RequestProfileCache()
                     if os.environ.get("RF_C3_PROFILE_CACHE") == "1" else None)
    network_options = {}
    reference = None
    reference_cells = None
    parallel = os.environ.get("RF_C3_WORKERS") == "2" and os.environ.get("RF_CRC_ENGINE") != "full"
    with ExitStack() as stack:
        from crc_engine_config import native_area_request_scope
        stack.enter_context(native_area_request_scope())
        lanes = []
        for lane in range(2 if parallel else 1):
            datasets, terrain_status, terrain_warning = open_terrain(terrain_directory())
            for ds in datasets:
                stack.callback(ds.close)
            cache = profile_cache if lane == 0 else (
                _RequestProfileCache() if profile_cache is not None else None)
            lanes.append((datasets, terrain_status, terrain_warning, cache, {}))
        executor = stack.enter_context(ThreadPoolExecutor(max_workers=2)) if parallel else None

        def evaluate(site, height, cap, deadline, lane):
            datasets, terrain_status, terrain_warning, cache, existing_cache = lanes[lane]
            request = deepcopy(settings)
            request['proposed_repeater']['coordinates'] = [site['lat'], site['lon']]
            request['proposed_repeater']['antenna_height_m'] = height
            request['max_path_evaluations'] = 10000
            budget = create_terrain_work_budget(maximum=cap)
            if cache is not None:
                budget.c3_profile_cache = cache
            from crc_engine_config import native_assessment_scope
            with native_assessment_scope():
                result = assess_coverage(
                    request, directory_rows=directory, datasets=datasets,
                    terrain_status=terrain_status, terrain_warning=terrain_warning,
                    budget=budget, deadline=deadline, existing_state_cache=existing_cache if network_mode else {})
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
            if network_mode:
                network_options[(site['id'], height)] = ([(c['cell_id'], c['area_m2'], c['existing_state'], c['proposed_local_state']) for c in cells], result.get('candidate_backhaul', {}))
            options.append({'site_id':site['id'],'lat':site['lat'],'lon':site['lon'],
                            'height_m':height,'cells':mapping,
                            'existing_margins': {c['cell_id']: c.get('existing_best_link_margin_db') for c in cells},
                            'cell_margins': {c['cell_id']: c.get('proposed_minimum_link_margin_db') for c in cells} if network_mode and os.environ.get('RF_PROPAGATION_MODEL') == 'crc_p1812' else {}})
    weights, diagnostics = assign_evidence_weights(
        reference_cells or generate_coverage_grid(
            settings['boundary'], resolution,
            max_cells=1000, include_geometry=True
        )['cells'],
        evidence['targets']
    )
    if network_mode:
        for option in options:
            cells, backhaul = network_options[(option['site_id'], option['height_m'])]
            option['cells'] = connected_cells([dict(zip(('cell_id','area_m2','existing_state','proposed_local_state'), c)) for c in cells], backhaul.get('state'), weights)
            option['network_backhaul'] = backhaul
            option['network_priority'] = 0 if backhaul.get('state') == 'pass' else (2 if backhaul.get('state') == 'fail' else 1)
            option['coverage_basis'] = 'conditional_gap_gain'
            if os.environ.get('RF_PROPAGATION_MODEL') == 'crc_p1812' and backhaul.get('state') == 'pass':
                # A bounded planning utility, not a probability of reception.
                # New coverage receives full credit; overlap requires a measured
                # model-margin improvement, with weak survey cells prioritised.
                utility = {}
                for cid, area, existing, proposed in cells:
                    new = option['cell_margins'].get(cid)
                    old = option['existing_margins'].get(cid)
                    if proposed != 'pass':
                        continue
                    if existing == 'fail':
                        utility[cid] = 1.0
                    elif existing == 'pass' and isinstance(new, (int, float)) and isinstance(old, (int, float)):
                        delta = new - old
                        if delta >= 3:
                            utility[cid] = min(1.0, delta / 20.0)
                option['cell_utility'] = utility
                option['cells'] = {cid: [area, 'pass' if cid in utility else 'fail'] for cid, area, _, _ in cells}

            if option['network_priority'] or not network['selected_ids']:
                # Unknown existing coverage is not an established gap. Retain local
                # RF alternatives, explicitly separate from connected gain.
                option['cells'] = {cid: [area, 'pass' if proposed == 'pass' and
                    (existing != 'pass' or weights.get(cid, 1) > 1) else 'fail']
                    for cid, area, existing, proposed in cells}
                option['coverage_basis'] = 'local_potential_unverified'

        network['complete_options_with_modelled_backhaul'] = sum(
            o['network_backhaul'].get('state') == 'pass' for o in options)
        network['complete_options'] = len(options)
        network['weak_reception_cells'] = [list(cid) for cid, weight in weights.items() if weight > 1]
        network['weak_reception_grid_m'] = resolution
        network['weak_reception_grid_center'] = grid_probe['projection_center']
        network['coverage_confidence'] = 'uncalibrated_or_partial' if any(c['status'] != 'estimated' or c.get('loss_ceiling_reached', False) or (c.get('survey_residual_mad_db') or 0) > 10 for c in calibration.values()) or not calibration else 'calibrated_predictions_only'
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
            **({'network_aware':network} if network_mode else {}),
            'limitations':['Historical rows are never proof of current weak reception; recent evidence needs independent repeated sessions.',
                           'Spatial and historical sampling is incomplete when observation cap is reached.',
                           ('Backhaul screened against recent probabilistic matches; onward connectivity unverified.' if network_mode else 'No backhaul-based selection; assess chosen sites separately with C3-H2.'),
                           'No verified live repeater activity, RF reception or network connectivity.',
                           'Wide-area initial ranking uses budget-aware coarse RF screening; numerical results depend on grid resolution. Selected-site inspection is separate at 1 km.',
                           'Heuristic priority weights are not reception probabilities.',
                           'Greedy selection is not a globally optimal combination.',
                           'Incomplete options are excluded; total budgets can bias results.',
                           'Installation access, permissions and practical mast feasibility are not assessed.']}
