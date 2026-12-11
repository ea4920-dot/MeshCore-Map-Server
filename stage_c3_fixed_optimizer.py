"""C3-L experimental fixed-coordinate, multi-height greedy coverage optimiser.

All inputs are modelled RF cell states. No field connectivity is inferred.
"""
from math import isfinite



def valid_cell_id(value):
    """Accept native RF grid IDs without converting their identity."""
    if type(value) in (str, int):
        return bool(value) if isinstance(value, str) else True
    if type(value) is tuple and len(value) == 2:
        return all(type(part) is int for part in value)
    return False

def margin_quality(option, cells, areas, weights):
    """Area-weighted bounded margin tie-break, not a probability estimate."""
    margins = option.get('cell_margins', {})
    return sum(areas[c] * weights.get(c, 1) * max(0, min(40, margins[c]))
               for c in cells if type(margins.get(c)) in (int, float) and isfinite(margins[c]))


def marginal_utility(option, passed, covered, achieved, areas, weights):
    if 'cell_utility' not in option:
        fresh = passed - covered
        return fresh, sum(areas[c] * weights.get(c, 1) for c in fresh)
    gains = {c: max(0.0, option['cell_utility'].get(c, 0) - achieved.get(c, 0)) for c in passed}
    fresh = {c for c, gain in gains.items() if gain > 0}
    return fresh, sum(areas[c] * weights.get(c, 1) * gains[c] for c in fresh)


def record_utility(option, passed, achieved):
    for c in passed:
        achieved[c] = max(achieved.get(c, 0), option.get('cell_utility', {}).get(c, 1))


def choose_installations(options, weights, *, top_n=5, max_height_m=15, min_gain_m2=0):
    """Choose at most one height per site, maximising new weighted pass cells.

    options: [{site_id, height_m, lat, lon, cells:{cell_id:[area_m2,state]}}]
    weights: {cell_id: priority_multiplier}; no evidence => weight 1.
    """
    if not isinstance(options, list) or not 1 <= len(options) <= 200:
        raise ValueError('expected 1..200 assessed options')
    if type(top_n) is not int or not 1 <= top_n <= 5:
        raise ValueError('top_n must be 1..5')
    if not isinstance(max_height_m, (int, float)) or not isfinite(max_height_m) or max_height_m <= 0:
        raise ValueError('invalid maximum height')
    if not isinstance(min_gain_m2, (int, float)) or not isfinite(min_gain_m2) or min_gain_m2 < 0:
        raise ValueError('invalid minimum gain')
    if not isinstance(weights, dict):
        raise ValueError('invalid cell priorities')
    for key, value in weights.items():
        if (not valid_cell_id(key) or
            (isinstance(key, str) and not key) or
            type(value) not in (float, int) or
            not isfinite(value) or value < 0):
            raise ValueError('invalid cell priority')
    baseline = None
    prepared = []
    seen = set()
    for option in options:
        site_id = option['site_id']
        height = option['height_m']
        if not isinstance(site_id, str) or not site_id or type(height) not in (float, int) or not isfinite(height) or height <= 0:
            raise ValueError('invalid site or height')
        if (site_id, height) in seen:
            raise ValueError('duplicate site-height assessment')
        seen.add((site_id, height))
        cells = option['cells']
        if not isinstance(cells, dict) or not cells:
            raise ValueError('missing RF cells')
        areas = {}
        passed = set()
        for cell_id, entry in cells.items():
            if (not valid_cell_id(cell_id) or
                (isinstance(cell_id, str) and not cell_id) or
                not isinstance(entry, (list, tuple)) or len(entry) != 2):
                raise ValueError('invalid RF cell')
            area, state = entry
            if type(area) not in (int, float) or not isfinite(area) or area < 0 or state not in ('pass', 'fail', 'unknown', 'unassessed'):
                raise ValueError('invalid RF cell state or area')
            areas[cell_id] = area
            if state == 'pass':
                passed.add(cell_id)
        if baseline is None:
            baseline = areas
        elif baseline != areas:
            raise ValueError('RF cell grids differ between site-height assessments')
        prepared.append((option, passed))
    if set(weights) - set(baseline):
        raise ValueError('priority references unknown RF cell')
    covered = set()
    achieved = {}
    used_sites = set()
    selected = []
    while len(selected) < top_n:
        ranked = []
        for option, passed in prepared:
            if option['site_id'] in used_sites or option['height_m'] > max_height_m:
                continue
            new, weighted = marginal_utility(option, passed, covered, achieved, baseline, weights)
            area = sum(baseline[c] for c in new - covered)
            # Prefer lower height for identical gain, then deterministic site ID.
            if weighted <= min_gain_m2: continue
            ranked.append((option.get('network_priority', 0), -weighted, -area, -margin_quality(option, new, baseline, weights), option['height_m'], option['site_id'], option, passed))
        if not ranked:
            break
        ranked.sort(key=lambda x: x[:6])
        _, neg_weighted, neg_area, _, _, _, chosen, passed = ranked[0]
        if -neg_weighted <= min_gain_m2:
            break
        selected.append({
            'site_id': chosen['site_id'], 'lat': chosen['lat'], 'lon': chosen['lon'],
            'height_m': chosen['height_m'],
            'marginal_modelled_local_area_m2': -neg_area,
            'weighted_marginal_area_m2_equivalent': -neg_weighted,
            'individual_modelled_local_area_m2': sum(baseline[c] for c in passed),
            'backhaul_state': 'not_assessed_in_optimizer',
        })
        covered.update(passed)
        record_utility(chosen, passed, achieved)
        used_sites.add(chosen['site_id'])
    return {
        'status': 'experimental_only', 'selected': selected,
        'total_distinct_modelled_area_m2': sum(baseline[c] for c in covered),
        'total_weighted_area_m2_equivalent': sum(baseline[c] * weights.get(c, 1.0) * achieved[c] for c in covered),
        'eligible_options': sum(o['height_m'] <= max_height_m for o, _ in prepared),
        'note': 'Greedy modelled coverage; no verified network connectivity or field reception.',
    }
