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
from stage_c3_backhaul_integration import summarize_selected_paths
from stage_c3_antenna_gain import compare_gain

MAX_BODY_BYTES = 64000
MAX_DIRECTORY = 10000
ALLOWED_HEIGHTS = (5, 8, 12)
_backhaul_busy = Lock()


def compute_site_backhaul(body, *, connect_readonly, dem_directory,
                          assess_connections=assess_candidate_connections):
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
        observations = [dict(r) for r in db.execute(
            '''SELECT kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id
               FROM observations WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?
               ORDER BY id DESC LIMIT ?''',
            (area['south'], area['north'], area['west'], area['east'], MAX_PLANNING_ROWS + 1))]
        if len(observations) > MAX_PLANNING_ROWS:
            raise PlanningLimitError('observation scan cap exceeded: cannot claim complete evidence')
    observed = summarize_observed_repeaters(observations, directory, area)
    # The connection validator needs raw RF profiles, not the normalised plan representation.
    validated['rf_configuration'] = source_plan.get('rf_configuration')
    validated['candidate_height_m'] = site['height_m']

    def connection_assessor(candidate, raw_request):
        checked = validate_connection_request(raw_request)
        return assess_connections(candidate, directory, checked, dem_dir=dem_directory())

    selected = {'id': site['id'], 'lat': site['lat'], 'lon': site['lon']}
    summary = summarize_selected_paths([selected], directory, observed, validated,
                                       connection_assessor, max_selected=1)
    result_site = summary['sites'][0]
    result_site['height_m'] = site['height_m']
    options = compare_gain({'backhaul_diagnostics': {'sites': [result_site]}},
                           gains=(3, 6), feeder_loss_db=0.5)['sites'][0]['options']
    return {
        'status': 'modelled_not_verified',
        'site': result_site,
        'antenna_options': [
            {'gain_dbi': o['gain_dbi'], 'screened_path_count': o['screened_path_count'],
             'paths': o['paths']} for o in options],
        'evidence': {
            'observations_scanned': observed['packet_rows_scanned'],
            'repeater_matches': observed['unique_matched_repeater_count'],
            'ambiguous_observations': observed['ambiguous_observations'],
            'partial_scan': summary['evidence_scan_partial'],
        },
        'limitations': [
            'Terrain-clear paths and theoretical RF margins do not establish a working backhaul.',
            'Historical last-hop hash evidence is probabilistic, not proof of repeater activity.',
            '3/6 dBi comparison assumes idealised gain towards the repeater; vertical antenna patterns are not modelled.',
            'Existing repeater radio parameters are user modelling assumptions, not measured hardware profiles.',
        ],
    }


def register_c3_backhaul(app, *, connect_readonly, dem_directory,
                         runner=compute_site_backhaul):
    @app.post('/api/lab/c3/backhaul')
    def c3_site_backhaul():
        if request.content_length is not None and request.content_length > MAX_BODY_BYTES:
            return jsonify(error='Backhaul request too large'), 413
        if not request.is_json:
            return jsonify(error='JSON required'), 415
        if not _backhaul_busy.acquire(blocking=False):
            return jsonify(error='Backhaul assessment busy'), 429
        try:
            return jsonify(runner(request.get_json(), connect_readonly=connect_readonly,
                                  dem_directory=dem_directory))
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
