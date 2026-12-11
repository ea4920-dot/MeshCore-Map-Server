"""C3-H2: local-only, read-only diagnostics for already selected RF candidates.

Terrain visibility, Fresnel clearance, and optional link-budget diagnostics are
kept separate from probabilistic historical repeater evidence. No on-air checks.
"""
from math import isfinite
from stage_c3_backhaul_evidence import classify_directory_evidence, assess_candidate_paths


def _coordinate_key(lat, lon):
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v) for v in (lat, lon)):
        return None
    return (round(lat, 7), round(lon, 7))


def join_directory_keys(paths, directory):
    """Recover keys from exact published coordinates only; ambiguity stays unresolved.

    The existing connection endpoint intentionally omits public keys. Never infer
    an identity by proximity or repeater name.
    """
    positions = {}
    for repeater in directory:
        key = _coordinate_key(repeater.get('lat'), repeater.get('lon'))
        if key is not None:
            positions.setdefault(key, set()).add(repeater['public_key'])
    out = []
    for path in paths:
        copy = dict(path)
        coordinate = _coordinate_key(path.get('lat'), path.get('lon'))
        matches = positions.get(coordinate, set())
        copy['public_key'] = next(iter(matches)) if len(matches) == 1 else None
        copy['identity_resolution'] = ('exact_unique_coordinate' if len(matches) == 1
                                       else 'ambiguous_coordinate' if matches else 'unresolved_coordinate')
        out.append(copy)
    return out


def summarize_selected_paths(selected, directory, observed_summary, plan, assess_connections,
                             *, max_selected=5):
    """Assess at most five selected sites using the existing bounded path engine.

    assess_connections(candidate, validated_connection_request) is injected.
    This does not create any HTTP endpoint or change the production planner.
    """
    if not isinstance(selected, list) or len(selected) > max_selected:
        raise ValueError('selected sites exceed diagnostic cap')
    evidence = classify_directory_evidence(directory, observed_summary)
    results = []
    for site in selected:
        candidate = {'lat': site['lat'], 'lon': site['lon']}
        request = {'candidate': candidate, 'area': plan['area'],
                   'candidate_height_m': plan['candidate_height_m'],
                   'existing_height_m': plan['existing_height_m'],
                   'max_radius_km': plan['max_radius_km'],
                   'radio_frequency_mhz': plan['radio_frequency_mhz'],
                   'fresnel_clearance_fraction': plan['fresnel_clearance_fraction'],
                   'rf_configuration': plan.get('rf_configuration')}
        result = assess_connections(candidate, request)
        if not isinstance(result, dict) or not isinstance(result.get('connections'), list):
            raise ValueError('invalid connection assessment response')
        joined = join_directory_keys(result['connections'], directory)
        annotation = assess_candidate_paths(site, joined, evidence)
        details = []
        for path, basic in zip(joined, annotation['paths']):
            rf = path.get('rf_diagnostics') or {}
            details.append({**basic,
                            'identity_resolution': path['identity_resolution'],
                            'name': path.get('name'), 'lat': path.get('lat'), 'lon': path.get('lon'),
                            'distance_km': path.get('distance_km'),
                            'fresnel_status': path.get('fresnel_status', 'unavailable'),
                            'rf_diagnostics': rf,
                            'rf_link_verified': False})
        results.append({'id': site['id'], 'lat': site['lat'], 'lon': site['lon'],
                        'backhaul_state': 'unknown_unverified',
                        'assessed_path_count': len(details),
                        'omitted_path_count': result.get('omitted_connection_count', 0),
                        'terrain_plausible_path_count': annotation['terrain_plausible_path_count'],
                        'paths': details})
    return {'status': 'experimental_only', 'evidence_scan_partial': evidence['scan_partial'],
            'sites': results, 'note': ('Directory positions, historical probabilistic last-hop matches, '
            'terrain LOS, Fresnel and optional RF diagnostics do not establish current activity or working backhaul.')}
