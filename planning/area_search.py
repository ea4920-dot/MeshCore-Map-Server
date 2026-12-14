"""Stage B3 bounded geographic exploration, before existing RF assessment.

Generates a diverse shortlist from an existing planner grid; scores are ONLY
geographic screening proxies, never predicted radio coverage or verified backhaul.
"""
from math import isfinite
from planning.repeater_planner import _candidate_grid
from planning.location_lab import distance_km

MAX_POOL = 441
MAX_TARGETS = 500
MAX_REPEATERS = 100


def _positive(value, name, allow_zero=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or (value < 0 if allow_zero else value <= 0):
        raise ValueError(f'{name} must be finite and {"nonnegative" if allow_zero else "positive"}')
    return float(value)


def geographic_exploration(request, targets, repeaters, *, limit=5, min_separation_km=1.0, selection_strategy='legacy'):
    """Select geographically diverse *unassessed* sites for later RF screening.

    target: lat/lon, weight; repeater: lat/lon. Repeater directory positions
    are potential backhaul candidates only; their activity is not assumed.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 5:
        raise ValueError('limit must be between 1 and 5')
    if selection_strategy not in ('legacy', 'marginal_targets'):
        raise ValueError('selection_strategy must be legacy or marginal_targets')
    separation = _positive(min_separation_km, 'min_separation_km')
    radius = _positive(request['max_radius_km'], 'max_radius_km')
    if len(targets) > MAX_TARGETS or len(repeaters) > MAX_REPEATERS:
        raise ValueError('evidence exceeds bounded search limits')
    grid = _candidate_grid(request)
    if len(grid) > MAX_POOL:
        raise ValueError('candidate grid exceeds bounded search limit')
    checked_targets = []
    for t in targets:
        weight = _positive(t['weight'], 'target weight', allow_zero=True)
        lat, lon = _position(t)
        checked_targets.append((lat, lon, weight))
    checked_repeaters = [_position(r) for r in repeaters]
    pool = []
    for i, point in enumerate(grid):
        lat, lon = _position(point)
        access = sum(weight * max(0, 1 - distance_km(lat, lon, tlat, tlon) / radius)
                     for tlat, tlon, weight in checked_targets)
        nearest = min((distance_km(lat, lon, rlat, rlon) for rlat, rlon in checked_repeaters), default=None)
        potential = nearest is not None and nearest <= radius
        pool.append({'id': f'explore-{i}', 'lat': lat, 'lon': lon,
                     'weak_target_access_proxy': round(access, 8),
                     'nearest_directory_repeater_km': nearest,
                     'directory_backhaul_within_radius': potential,
                     'radio_assessed': False})
    # Without observed targets, proxy scores do not identify coverage gaps.
    # Select spatially balanced *exploration samples*, never recommendations.
    no_target_evidence = not any(weight > 0 for _, _, weight in checked_targets)
    selected = []
    if no_target_evidence:
        center_lat = (request['area']['south'] + request['area']['north']) / 2
        center_lon = (request['area']['west'] + request['area']['east']) / 2
        remaining = list(pool)
        while remaining and len(selected) < limit:
            eligible = [site for site in remaining if all(
                distance_km(site['lat'], site['lon'], other['lat'], other['lon']) >= separation
                for other in selected)]
            if not eligible:
                break
            if not selected:
                site = min(eligible, key=lambda p: (
                    distance_km(p['lat'], p['lon'], center_lat, center_lon), p['id']))
            else:
                site = max(eligible, key=lambda p: (
                    min(distance_km(p['lat'], p['lon'], q['lat'], q['lon']) for q in selected),
                    -int(p['id'].split('-')[1])))
            selected.append(site)
            remaining.remove(site)
    elif selection_strategy == 'marginal_targets':
        # Greedy facility-location proxy: select sites that add access to
        # *different observed weak/uncertain targets*, rather than repeatedly
        # scoring the same target neighbourhood. This is NOT RF coverage.
        # Each target's best previously selected access is retained.
        best_access = [0.0] * len(checked_targets)
        remaining = list(pool)
        while remaining and len(selected) < limit:
            eligible = [site for site in remaining if all(
                distance_km(site['lat'], site['lon'], other['lat'], other['lon']) >= separation
                for other in selected)]
            if not eligible:
                break
            def marginal(site):
                gain = 0.0
                for j, (tlat, tlon, weight) in enumerate(checked_targets):
                    access = max(0.0, 1.0 - distance_km(site['lat'], site['lon'], tlat, tlon) / radius)
                    gain += weight * max(0.0, access - best_access[j])
                return gain
            site = min(eligible, key=lambda p: (
                -round(marginal(p), 10),
                -int(p['directory_backhaul_within_radius']),
                p['lat'], p['lon'], p['id']))
            selected.append(site)
            remaining.remove(site)
            for j, (tlat, tlon, weight) in enumerate(checked_targets):
                best_access[j] = max(best_access[j], max(0.0,
                    1.0 - distance_km(site['lat'], site['lon'], tlat, tlon) / radius))
    else:
        # Legacy geographic preselection, unchanged for public planning.
        remaining = sorted(pool, key=lambda p: (-p['weak_target_access_proxy'],
                           -int(p['directory_backhaul_within_radius']), p['lat'], p['lon'], p['id']))
        for site in remaining:
            if any(distance_km(site['lat'], site['lon'], other['lat'], other['lon']) < separation for other in selected):
                continue
            selected.append(site)
            if len(selected) == limit:
                break
    return {'status': 'insufficient_survey_evidence' if no_target_evidence else 'geographic_preselection_only',
            'grid_points_evaluated': len(pool), 'selection_strategy': selection_strategy, 'shortlist': selected,
            'note': ('No usable weak/uncertain wardriving targets: positions are spatially balanced '
                     'exploration samples, not evidence-based recommendations. ' if no_target_evidence else '') +
                    'No RF, terrain, active-network or coverage-gain claims. Assess each site with the existing coverage engine before ranking.'}


def _position(record):
    lat, lon = record['lat'], record['lon']
    for value, name, lower, upper in ((lat, 'lat', -90, 90), (lon, 'lon', -180, 180)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or not lower <= value <= upper:
            raise ValueError(f'invalid {name}')
    return float(lat), float(lon)
