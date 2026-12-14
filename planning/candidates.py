"""Experimental, bounded terrain-aware candidate pool for Stage C3.

No radio coverage claims, active-repeater inference, database writes or API changes.
Candidate pool is for subsequent assessment by the existing 1 km RF engine.
"""
from math import isfinite
from planning.repeater_planner import _candidate_grid
from planning.location_lab import distance_km

MAX_GRID = 441
MAX_TARGETS = 500
MAX_REPEATERS = 100
MAX_POOL_SIZE = 20


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def propose_candidate_pool(planning, targets, repeaters, *, terrain_elevation=None,
                           pool_size=12, min_separation_km=1.0):
    """Return a deterministic geographically diverse *unassessed* candidate pool.

    terrain_elevation(lat, lon) must return metres or None, and is an injected,
    read-only terrain sampler. Higher elevation is a weak exploration proxy, not
    evidence of RF coverage or backhaul. Elevation is normalized within the grid.
    When terrain is missing, geographic exploration remains available.
    """
    if isinstance(pool_size, bool) or not isinstance(pool_size, int) or not 1 <= pool_size <= MAX_POOL_SIZE:
        raise ValueError('pool_size must be an integer from 1 to 20')
    if not _finite(min_separation_km) or min_separation_km <= 0:
        raise ValueError('invalid minimum separation')
    radius = planning['max_radius_km']
    if not _finite(radius) or radius <= 0:
        raise ValueError('invalid max radius')
    if len(targets) > MAX_TARGETS or len(repeaters) > MAX_REPEATERS:
        raise ValueError('evidence exceeds search limits')
    if terrain_elevation is not None and not callable(terrain_elevation):
        raise ValueError('terrain_elevation must be callable')
    grid = _candidate_grid(planning)
    if len(grid) > MAX_GRID:
        raise ValueError('candidate grid exceeds search limit')
    for item in targets:
        if not all(_finite(item.get(k)) for k in ('lat', 'lon', 'weight')) or item['weight'] < 0:
            raise ValueError('invalid target')
    for item in repeaters:
        if not all(_finite(item.get(k)) for k in ('lat', 'lon')):
            raise ValueError('invalid repeater coordinate')
    sites = []
    for i, point in enumerate(grid):
        lat, lon = point['lat'], point['lon']
        height = terrain_elevation(lat, lon) if terrain_elevation else None
        if height is not None and not _finite(height):
            raise ValueError('terrain sampler must return finite metres or None')
        nearest = min((distance_km(lat, lon, r['lat'], r['lon']) for r in repeaters), default=None)
        sites.append({'id': f'explore-{i}', 'lat': lat, 'lon': lon,
                      'ground_elevation_m': float(height) if height is not None else None,
                      'nearest_directory_repeater_km': nearest,
                      'directory_backhaul_within_radius': nearest is not None and nearest <= radius,
                      'radio_assessed': False})
    known = [s['ground_elevation_m'] for s in sites if s['ground_elevation_m'] is not None]
    lo, hi = (min(known), max(known)) if known else (0, 0)
    for site in sites:
        h = site['ground_elevation_m']
        site['relative_elevation_proxy'] = ((h - lo) / (hi - lo) if h is not None and hi > lo else 0.0)
    selected = []
    best_target_access = [0.0] * len(targets)
    center_lat = (planning['area']['south'] + planning['area']['north']) / 2
    center_lon = (planning['area']['west'] + planning['area']['east']) / 2
    while len(selected) < pool_size:
        eligible = [s for s in sites if s not in selected and all(
            distance_km(s['lat'], s['lon'], other['lat'], other['lon']) >= min_separation_km
            for other in selected)]
        if not eligible:
            break
        def access(site, target):
            return max(0.0, 1.0 - distance_km(site['lat'], site['lon'], target['lat'], target['lon']) / radius)
        def score(site):
            marginal = sum(t['weight'] * max(0.0, access(site, t) - best_target_access[j])
                           for j, t in enumerate(targets))
            separation = (min(distance_km(site['lat'], site['lon'], p['lat'], p['lon']) for p in selected)
                          if selected else distance_km(site['lat'], site['lon'], center_lat, center_lon))
            # Without targets, sample spatially across the area; do not let the
            # weak elevation proxy collapse all proposals onto one hill.
            if not any(t['weight'] > 0 for t in targets):
                return (separation if selected else -separation,
                        site['relative_elevation_proxy'] * 0.001)
            return (marginal, site['relative_elevation_proxy'] * 0.001,
                    separation * 0.00001)
        chosen = min(eligible, key=lambda s: (tuple(-round(x, 9) for x in score(s)), s['id']))
        selected.append(chosen)
        for j, target in enumerate(targets):
            best_target_access[j] = max(best_target_access[j], access(chosen, target))
    return {'status': 'experimental_unassessed_candidate_pool',
            'grid_points_evaluated': len(sites), 'candidate_pool': selected,
            'terrain_sampled_points': len(known),
            'has_usable_wardriving_targets': any(t['weight'] > 0 for t in targets),
            'note': 'Terrain elevation and proximity are exploration proxies only. No RF screening or verified backhaul. Assess candidates with the existing 1 km engine before ranking.'}
