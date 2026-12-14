"""Manual site assessment orchestration, independent of Flask application setup."""
import os
import math
import time
from contextlib import closing


def assess_site(*, request, jsonify, logger, _assessment_number, _open_dem,
                dem_directory, connect_readonly, validate_coverage_assessment_request,
                run_coverage_assessment, create_terrain_work_budget):
    """Bounded manual-site assessment using the shared RF engine."""
    from planning.planner_endpoint import _busy
    from planning.assessment_service import (network_scenario, load_calibration_packets,
        calibrate_existing_profiles, _RequestProfileCache)
    from network.current_evidence import load_bounded_observations
    from planning.repeater_planner import _valid_directory_positions, _los_analysis
    if not request.is_json:
        return jsonify(error='JSON request required'), 415
    if request.content_length is not None and request.content_length > 4096:
        return jsonify(error='Request too large'), 413
    try:
        body = request.get_json()
        if not isinstance(body, dict) or set(body) != {'lat','lon','height','gain'}:
            raise ValueError('Expected location, maximum height and gain')
        lat = _assessment_number(body['lat'], 'latitude', -79, 79)
        lon = _assessment_number(body['lon'], 'longitude', -179, 179)
        height, gain = body['height'], body['gain']
        if type(height) not in (int,float) or height not in (3,5,8,10,12) or type(gain) not in (int,float) or gain not in (3,6):
            raise ValueError('Unsupported antenna configuration')
    except (ValueError, TypeError, KeyError) as error:
        return jsonify(error=str(error)), 400
    if os.environ.get('RF_PROPAGATION_MODEL') != 'crc_p1812':
        return jsonify(error='Site Assessment requires CRC propagation mode'), 422
    if not _busy.acquire(blocking=False):
        return jsonify(error='Planner busy; try again'), 429
    datasets = []
    from contextlib import ExitStack
    from rf.crc_engine_config import native_site_scope
    resources = ExitStack()
    try:
        resources.enter_context(native_site_scope())
        from rasterio.warp import transform_bounds
        from rf.coverage_screening import screen_radio_path
        datasets, status, warning = _open_dem(dem_directory())
        if not datasets:
            return jsonify(error='Terrain unavailable', detail=warning), 422
        extents = [transform_bounds(ds.crs, 'EPSG:4326', *ds.bounds) for ds in datasets if ds.crs]
        if not extents:
            return jsonify(error='Terrain extent unavailable'), 422
        # Internal safety envelope, not a claimed radio horizon.
        dy = 120 / 111.195
        dx = dy / max(.1, math.cos(math.radians(lat)))
        bounds = dict(south=max(-79,lat-dy,min(e[1] for e in extents)),
                      north=min(79,lat+dy,max(e[3] for e in extents)),
                      west=max(-179,lon-dx,min(e[0] for e in extents)),
                      east=min(179,lon+dx,max(e[2] for e in extents)))
        if not bounds['south'] < lat < bounds['north'] or not bounds['west'] < lon < bounds['east']:
            return jsonify(error='Selected site outside available terrain extent'), 422
        deadline = time.monotonic()+25
        profile_cache = _RequestProfileCache()
        allocations = []
        def stage_budget(cap):
            item = create_terrain_work_budget(maximum=cap)
            item.path_sample_limit = 16384
            item.c3_profile_cache = profile_cache
            allocations.append((cap, item))
            return item
        budget = stage_budget(100000)
        def radio(g):
            return dict(transmit_power_dbm=22, transmit_antenna_gain_dbi=g,
                receive_antenna_gain_dbi=g, transmit_system_loss_db=.5,
                receive_system_loss_db=.5, receiver_sensitivity_dbm=-125)
        with closing(connect_readonly()) as db:
            directory = [dict(r) for r in db.execute('SELECT public_key,name,lat,lon FROM repeaters ORDER BY public_key LIMIT 10001')]
            if len(directory)>10000:
                raise ValueError('Directory scan limit reached')
            observations, sampling = load_bounded_observations(db,bounds,10000)
            ids, network = network_scenario(observations,directory,_valid_directory_positions(directory,bounds,120),bounds,{})
            packets, calibration_sampling = load_calibration_packets(db,bounds,directory,ids)
        settings = dict(existing_radio_profiles={k:radio(3) for k in ids},receiver_radio_profile=radio(3),radio_frequency_mhz=869.618)
        calibration_budget = stage_budget(100000)
        calibration_deadline = min(deadline,time.monotonic()+1.5)
        def terrain_loss(rec, y, x):
            if not calibration_budget.check_deadline(calibration_deadline):
                return None
            return _los_analysis(datasets,(float(rec['lat']),float(rec['lon'])),(y,x),10,2,
                radio_frequency_mhz=869.618,budget=calibration_budget,deadline=calibration_deadline).get('basic_transmission_loss_db')
        profiles, calibration = calibrate_existing_profiles(packets,directory,ids,settings,bounds,terrain_loss=terrain_loss)
        links = []
        for rec in network['selected_repeaters']:
            key = rec['public_key']
            target = next(r for r in directory if r['public_key']==key)
            link = screen_radio_path((lat,lon),(float(target['lat']),float(target['lon'])),height,10,
                radio_frequency_mhz=869.618,transmitter_radio_profile=radio(gain),receiver_radio_profile=profiles[key],
                required_link_margin_db=0,fresnel_clearance_fraction=.6,network_assumptions_available=True,
                datasets=datasets,budget=budget,deadline=deadline)
            links.append(dict(public_key=key,name=rec['name'],lat=target['lat'],lon=target['lon'],state=link['state'],margin=link.get('minimum_link_margin_db')))
        # Compare heights on a common local grid; wide coverage is a separate coarse pass.
        near = dict(south=max(bounds['south'],lat-5/111.195),north=min(bounds['north'],lat+5/111.195),
                    west=max(bounds['west'],lon-5/111.195/max(.1,math.cos(math.radians(lat)))),
                    east=min(bounds['east'],lon+5/111.195/max(.1,math.cos(math.radians(lat)))))
        cache = {}
        def assess(area, resolution, h, budget, backhaul=None):
            doc = validate_coverage_assessment_request(dict(boundary=area,cell_size_m=resolution,
                active_repeater_ids=ids or None,existing_antenna_height_m=10,existing_radio_profiles=profiles,
                proposed_repeater=dict(coordinates=[lat,lon],antenna_height_m=h,radio_profile=radio(gain)),
                receiver_radio_profile=radio(3),receiver_antenna_height_m=2,radio_frequency_mhz=869.618,
                fresnel_clearance_fraction=.6,required_link_margin_db=0,direction='bidirectional'))
            return run_coverage_assessment(doc,directory_rows=directory,datasets=datasets,terrain_status=status,
                terrain_warning=warning,budget=budget,deadline=deadline,existing_state_cache=cache, manual_backhaul=backhaul, manual_origin=(lat,lon))
        passing = next((x for x in links if x['state']=='pass'), None)
        direct = dict(state='pass' if passing else ('unassessed' if any(x['state']=='unassessed' for x in links) else 'unknown' if not links or any(x['state']=='unknown' for x in links) else 'fail'),
                      preferred_repeater_id=passing['public_key'] if passing else None)
        # Local height comparison retains a separate allocation.
        near_result = None
        wide = None
        comparisons = []
        best = None
        height_budget = stage_budget(200000)
        for h in (v for v in (12,10,8,5,3) if v<=height):
            if height_budget.remaining<=0 or time.monotonic()>=deadline:
                break
            result = assess(near,2000,h,height_budget,direct if h==height else None)
            if h == height:
                near_result = result
            complete = result.get('status')=='available' and result['computation_limits']['status']=='not_reached'
            score = (result.get('definite_modelled_additional_local_area_m2') or 0)+(result.get('signal_improvement_overlap_area_m2') or 0)
            viable = result['candidate_backhaul']['state']=='pass'
            comparisons.append(dict(height=h,complete=complete,improvement_area_m2=score,backhaul=result['candidate_backhaul']['state']))
        eligible = [x for x in comparisons if x['complete'] and x['backhaul']=='pass']
        if len(comparisons)==sum(v<=height for v in (12,10,8,5,3)) and all(x['complete'] for x in comparisons) and eligible:
            peak = max(x['improvement_area_m2'] for x in eligible)
            best = min(x['height'] for x in eligible if x['improvement_area_m2']>=peak*.95)
        if time.monotonic()<deadline:
            wide_budget = stage_budget(800000)
            def extent_at(km):
                dy = km/111.195; dx = dy/max(.1,math.cos(math.radians(lat)))
                return dict(south=max(bounds['south'],lat-dy),north=min(bounds['north'],lat+dy),west=max(bounds['west'],lon-dx),east=min(bounds['east'],lon+dx))
            search = extent_at(60)
            wide = assess(search,24000,height,wide_budget,direct)
            # Expand only on positive outer-band evidence; unknown remains unknown.
            outer = any(c['proposed_local_state']=='pass' and max(abs(c['sample_point']['lat']-lat)*111.195,abs(c['sample_point']['lon']-lon)*111.195*math.cos(math.radians(lat))) >= 36 for c in wide['cells'])
            if outer and search != bounds and wide_budget.remaining >= 100000 and time.monotonic()<deadline:
                expanded = assess(bounds,48000,height,wide_budget,direct)
                if expanded['status']=='available':
                    wide = expanded
                    search = bounds
            bounds = search
        # Coarse cells are screening samples, not displayable coverage areas.
        # Refine passing and near-threshold samples, including distant islands.
        refinements = []
        if wide:
            promising = [c for c in wide['cells'] if c['proposed_local_state']=='pass' or
                         (c.get('proposed_minimum_link_margin_db') is not None and
                          c['proposed_minimum_link_margin_db'] >= 0)]
            promising.sort(key=lambda c: (c['proposed_local_state']!='pass',
                -c['proposed_minimum_link_margin_db']))
            for cell in promising[:8]:
                if wide_budget.remaining < 20000 or time.monotonic() >= deadline:
                    break
                # Use the entire parent envelope, rather than a 12 km square
                # around its centre. Fine samples remain estimates in their own grid.
                coords = [pt for polygon in cell['geometry']['coordinates']
                          for ring in polygon for pt in ring]
                area = dict(south=max(bounds['south'],min(pt[1] for pt in coords)),
                            north=min(bounds['north'],max(pt[1] for pt in coords)),
                            west=max(bounds['west'],min(pt[0] for pt in coords)),
                            east=min(bounds['east'],max(pt[0] for pt in coords)))
                if area['south'] < area['north'] and area['west'] < area['east']:
                    detail = assess(area,6000,height,wide_budget,direct)
                    refinements.append(detail)
        return jsonify(coverage=wide, refinements=refinements, local_coverage=near_result, links=links, heights=comparisons, recommended_height=best,
            assessed_height=height, network=network, calibration=calibration, calibration_sampling=calibration_sampling,
            observation_sampling=sampling, terrain_work_units=sum(cap-item.remaining for cap,item in allocations),
            extent=bounds, extent_note='Wide-area screening samples are points, not coverage polygons. Selective 6 km predictions and local 2 km predictions are shown separately. Unsampled areas remain unknown. Search is bounded by terrain, work and a 120 km safety envelope. Height comparison is local.',
            verified_connectivity=False)
    except (ValueError, TypeError, KeyError) as error:
        return jsonify(error='Site assessment unavailable',detail=str(error)),422
    except Exception:
        logger.exception('Manual site assessment failed')
        return jsonify(error='Site assessment unavailable'),503
    finally:
        try:
            resources.close()
        finally:
            try:
                for ds in datasets:
                    ds.close()
            finally:
                _busy.release()
