"""Bounded per-site C3 backhaul/terrain/evidence HTTP assessment.

Uses the existing terrain/LOS/Fresnel/RF engine and historical last-hop
classifier. No field contact or repeater activity is verified.
"""
from contextlib import closing
from math import isfinite
from threading import Lock

from flask import jsonify, request
from repeater_planner import (validate_plan_request, validate_connection_request,
                              assess_candidate_connections, summarize_observed_repeaters,
                              MAX_PLANNING_ROWS, PlanningLimitError)
from stage_c3_backhaul_integration import summarize_selected_paths, join_directory_keys
from stage_c3_current_evidence import load_bounded_observations
from stage_c3_antenna_gain import compare_gain
from repeater_matching import load_matcher
from stage_d2_locations import list_confirmations

MAX_BODY_BYTES = 64000
MAX_DIRECTORY = 10000
ALLOWED_HEIGHTS = (3, 5, 8, 10, 12)
_backhaul_busy = Lock()


def compute_site_backhaul(body, *, connect_readonly, dem_directory,
                          assess_connections=assess_candidate_connections,
                          use_confirmed=False):
    """Explicit, independently bounded site assessment using only read-only DB queries."""
    if not isinstance(body, dict) or set(body) != {'planning', 'site'}:
        raise ValueError('planning and site objects are required')
    source_plan = body['planning']
    validated = validate_plan_request(source_plan)
    site = body['site']
    if not isinstance(site, dict) or set(site) != {'id', 'lat', 'lon', 'height_m'}:
        raise ValueError('site requires id, lat, lon and height_m')
    if not isinstance(site['id'], str) or not 1 <= len(site['id']) <= 100:
        raise ValueError('invalid site ID')
    if type(site['height_m']) not in (int, float) or site['height_m'] not in ALLOWED_HEIGHTS:
        raise ValueError('site height must match one of the assessed installation heights')
    for k, lower, upper in (('lat', -90, 90), ('lon', -180, 180)):
        x = site[k]
        if type(x) not in (int, float) or not isfinite(x) or not lower <= x <= upper:
            raise ValueError('invalid site coordinates')
    area = validated['area']
    if not (area['south'] <= site['lat'] <= area['north'] and
            area['west'] <= site['lon'] <= area['east']):
        raise ValueError('site must lie inside planning bounds')
    with closing(connect_readonly()) as db:
        directory = [dict(r) for r in db.execute(
            'SELECT public_key,name,lat,lon FROM repeaters ORDER BY name,public_key LIMIT ?',
            (MAX_DIRECTORY + 1,))]
        if len(directory) > MAX_DIRECTORY:
            raise PlanningLimitError('repeater directory scan cap exceeded')
        # Confirmed coordinates are intentionally used only for authenticated
        # inspections. The public endpoint continues to expose published positions.
        confirmations = {}
        if use_confirmed:
            # Old or minimal test databases may not yet have the D2 table.
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                "AND name='d2_confirmed_locations'").fetchone()
            if exists:
                confirmations = list_confirmations(db)
        observations, sampling = load_bounded_observations(db, area, MAX_PLANNING_ROWS)
        matcher = load_matcher(db, directory)
    effective_directory = []
    for repeater in directory:
        item = dict(repeater)
        confirmed = confirmations.get(str(item['public_key']).lower())
        if confirmed:
            item['lat'], item['lon'] = confirmed['lat'], confirmed['lon']
            item['_existing_height_m'] = confirmed['height_min_m']
        effective_directory.append(item)
    # A sampled scan cannot prove absence of repeater activity. Preserve the
    # partial-scan state throughout the backhaul evidence classifier.
    observed = summarize_observed_repeaters(
        observations, directory, area, scan_capped=sampling['sampled'], matcher=matcher)
    # The connection validator needs raw RF profiles, not the normalised plan representation.
    validated['rf_configuration'] = source_plan.get('rf_configuration')
    validated['candidate_height_m'] = site['height_m']

    def connection_assessor(candidate, raw_request):
        checked = validate_connection_request(raw_request)
        return assess_connections(candidate, effective_directory, checked, dem_dir=dem_directory())

    selected = {'id': site['id'], 'lat': site['lat'], 'lon': site['lon']}
    summary = summarize_selected_paths([selected], effective_directory, observed, validated,
                                       connection_assessor, max_selected=1)
    result_site = summary['sites'][0]
    result_site['height_m'] = site['height_m']
    # Each assessed path retains its provenance. No location is inferred by
    # proximity: only a unique exact coordinate-to-key match is accepted.
    lower_by_key = {}
    for path in result_site['paths']:
        key = path.get('public_key')
        confirmed = confirmations.get(key) if key else None
        if confirmed:
            path['location_source'] = 'user_confirmed'
            path['existing_height_source'] = 'user_estimated_range'
            path['height_range_m'] = [confirmed['height_min_m'], confirmed['height_max_m']]
            lower_by_key[key] = path
        else:
            path['location_source'] = ('unresolved_coordinate' if path.get('identity_resolution') == 'ambiguous_coordinate' else 'published_directory')
            path['existing_height_source'] = 'planning_assumption'
    # A separate bounded upper-height terrain/RF pass is required. Merely
    # adjusting a link margin cannot model changed Fresnel/LOS clearance.
    upper_by_key = {}
    upper_directory = []
    for item in effective_directory:
        key = item['public_key']
        if key not in lower_by_key:
            continue
        confirmed = confirmations[key]
        if confirmed['height_max_m'] == confirmed['height_min_m']:
            upper_by_key[key] = lower_by_key[key]
        else:
            upper_directory.append({**item, '_existing_height_m': confirmed['height_max_m']})
    if upper_directory:
        candidate = {'lat': site['lat'], 'lon': site['lon']}
        raw_request = {
            'candidate': candidate, 'area': validated['area'],
            'candidate_height_m': site['height_m'],
            'existing_height_m': validated['existing_height_m'],
            'max_radius_km': validated['max_radius_km'],
            'radio_frequency_mhz': validated['radio_frequency_mhz'],
            'fresnel_clearance_fraction': validated['fresnel_clearance_fraction'],
            'rf_configuration': source_plan.get('rf_configuration'),
        }
        upper_result = assess_connections(candidate, upper_directory,
                                          validate_connection_request(raw_request),
                                          dem_dir=dem_directory())
        joined_upper = join_directory_keys(upper_result['connections'], upper_directory)
        for path in joined_upper:
            if path['public_key'] is not None:
                upper_by_key[path['public_key']] = path
    for key, lower in lower_by_key.items():
        upper = upper_by_key.get(key)
        def endpoint_state(path):
            if path is None:
                return {'terrain_status': 'unassessed', 'fresnel_status': 'unassessed',
                        'rf_status': 'unassessed'}
            return {'terrain_status': path.get('terrain_status', path.get('status', 'unassessed')),
                    'fresnel_status': path.get('fresnel_status', 'unassessed'),
                    'rf_status': (path.get('rf_diagnostics') or {}).get('status', 'unavailable')}
        lower_state, upper_state = endpoint_state(lower), endpoint_state(upper)
        lower['height_range_assessment'] = {
            'lower': lower_state, 'upper': upper_state,
            'both_terrain_clear': all(x['terrain_status'] == 'terrain_clear'
                                      for x in (lower_state, upper_state)),
            'both_fresnel_sufficient': all(x['fresnel_status'] == 'sufficient_fresnel_clearance'
                                           for x in (lower_state, upper_state)),
            'upper_assessed': upper is not None and upper_state['terrain_status'] in ('terrain_clear', 'terrain_blocked'),
            'interpretation': 'Both bounds are theoretical, not a verified RF link.',
        }
    options = compare_gain({'backhaul_diagnostics': {'sites': [result_site]}},
                           gains=(3, 6), feeder_loss_db=0.5)['sites'][0]['options']
    # Retain the legacy lower-bound gain comparison for compatibility. Add
    # conservative two-bound counts without claiming that intermediate heights
    # have been assessed or that any RF link is verified.
    for option in options:
        robust_count = 0
        for choice in option['paths']:
            key = choice.get('public_key')
            if key not in lower_by_key:
                continue
            upper = upper_by_key.get(key)
            upper_plausible = False
            if upper is not None:
                upper_option = compare_gain(
                    {'backhaul_diagnostics': {'sites': [{'id': site['id'],
                     'paths': [{**upper, 'terrain_status': upper.get('terrain_status', upper.get('status'))}]}]}},
                    gains=(option['gain_dbi'],), feeder_loss_db=0.5)['sites'][0]['options'][0]
                upper_plausible = upper_option['paths'][0]['screened_plausible']
            choice['height_range_screening'] = {
                'lower_screened_plausible': choice['screened_plausible'],
                'upper_screened_plausible': upper_plausible if upper is not None else None,
                'both_bounds_screened_plausible': bool(choice['screened_plausible'] and upper_plausible),
            }
            robust_count += int(choice['height_range_screening']['both_bounds_screened_plausible'])
        option['robust_height_range_path_count'] = robust_count
    return {
        'status': 'modelled_not_verified',
        'confirmed_locations_applied': bool(lower_by_key),
        'site': result_site,
        'antenna_options': [
            {'gain_dbi': o['gain_dbi'], 'screened_path_count': o['screened_path_count'],
             'robust_height_range_path_count': o['robust_height_range_path_count'],
             'paths': o['paths']} for o in options],
        'evidence': {
            'observations_scanned': observed['packet_rows_scanned'],
            'repeater_matches': observed['unique_matched_repeater_count'],
            'ambiguous_observations': observed['ambiguous_observations'],
            'partial_scan': summary['evidence_scan_partial'],
            'sampling': sampling,
        },
        'limitations': [
            'Terrain-clear paths and theoretical RF margins do not establish a working backhaul.',
            'Historical last-hop hash evidence is probabilistic, not proof of repeater activity.',
            'When sampling is partial, missing repeater matches are unknown rather than evidence of inactivity.',
            '3/6 dBi comparison assumes idealised gain towards the repeater; vertical antenna patterns are not modelled.',
            'Existing repeater radio parameters are user modelling assumptions, not measured hardware profiles.',
            'User-confirmed coordinates and estimated height ranges are not RF or activity verification.',
            'Only the height-range endpoints are screened; intermediate heights are not proven.',
        ],
    }


def register_c3_backhaul(app, *, connect_readonly, dem_directory,
                         runner=compute_site_backhaul, authorized=None):
    @app.post('/api/lab/c3/backhaul')
    def c3_site_backhaul():
        if request.content_length is not None and request.content_length > MAX_BODY_BYTES:
            return jsonify(error='Backhaul request too large'), 413
        if not request.is_json:
            return jsonify(error='JSON required'), 415
        # A public request MUST NOT receive private user-confirmed positions.
        # Supplying an invalid token fails closed rather than silently falling back.
        has_token = bool(request.headers.get('Authorization'))
        if has_token and (authorized is None or not authorized()):
            return jsonify(error='Unauthorized'), 401
        if not _backhaul_busy.acquire(blocking=False):
            return jsonify(error='Backhaul assessment busy'), 429
        try:
            return jsonify(runner(request.get_json(), connect_readonly=connect_readonly,
                                  dem_directory=dem_directory,
                                  **({'use_confirmed': True} if has_token and runner is compute_site_backhaul else {})))
        except PlanningLimitError as error:
            return jsonify(error='Backhaul assessment limit exceeded', detail=str(error)), 413
        except (TypeError, ValueError, KeyError) as error:
            return jsonify(error='Invalid backhaul request', detail=str(error)), 400
        except OSError:
            app.logger.exception('C3 backhaul terrain/database access failed')
            return jsonify(error='Backhaul terrain or data unavailable'), 503
        except Exception:
            app.logger.exception('C3 backhaul assessment failed')
            return jsonify(error='Backhaul assessment unavailable'), 503
        finally:
            _backhaul_busy.release()
