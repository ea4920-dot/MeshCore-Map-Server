"""Experimental survey-target diversity selector; NOT a radio coverage model.

Uses the same candidate grid and 500 m weak/uncertain targets as the existing
planner. Does not modify production candidate selection or infer coverage in
unsurveyed cells. A candidate's target reach is a geographic proximity proxy.
"""
import math


def distance_km(lat1, lon1, lat2, lon2):
    a1, a2 = math.radians(lat1), math.radians(lat2)
    da = a2 - a1
    db = math.radians(lon2 - lon1)
    h = math.sin(da / 2) ** 2 + math.cos(a1) * math.cos(a2) * math.sin(db / 2) ** 2
    return 6371.0088 * 2 * math.asin(min(1.0, math.sqrt(h)))


def compare_site_diversity(candidates, targets, count=5, radius_km=5.0, min_separation_km=0.5):
    """Greedy weighted incremental target access, with deterministic tie-breaking.

    candidates: list of dicts with lat, lon and optional score.
    targets: list of dicts with lat, lon, weight.
    Returns a report, not validated coverage or actual repeater placements.
    """
    if not isinstance(count, int) or not 1 <= count <= 5:
        raise ValueError('count must be between 1 and 5')
    if not 0 < radius_km <= 100 or min_separation_km < 0:
        raise ValueError('invalid radius or separation')
    if len(candidates) > 441 or len(targets) > 500:
        raise ValueError('input exceeds planner bounds')
    for item in [*candidates, *targets]:
        if not -90 <= float(item['lat']) <= 90 or not -180 <= float(item['lon']) <= 180:
            raise ValueError('invalid coordinates')
    weights = [max(0.0, float(t.get('weight', 1))) for t in targets]
    total_weight = sum(weights)
    # A gradual distance discount, matching the planner's proximity proxy.
    reach = []
    for site in candidates:
        reach.append([
            weight * (1 - 0.5 * d / radius_km) if (d := distance_km(site['lat'], site['lon'], t['lat'], t['lon'])) <= radius_km else 0.0
            for t, weight in zip(targets, weights)
        ])
    chosen = []
    best_by_target = [0.0] * len(targets)
    for _ in range(min(count, len(candidates))):
        options = []
        for i, site in enumerate(candidates):
            if i in chosen or any(distance_km(site['lat'], site['lon'], candidates[j]['lat'], candidates[j]['lon']) < min_separation_km for j in chosen):
                continue
            gain = sum(max(0.0, value - previous) for value, previous in zip(reach[i], best_by_target))
            options.append((gain, float(site.get('score', 0)), -i, i))
        if not options:
            break
        gain, _, _, i = max(options)
        if gain <= 0 and total_weight > 0:
            break
        chosen.append(i)
        best_by_target = [max(a, b) for a, b in zip(best_by_target, reach[i])]
    cumulative = [0.0] * len(targets)
    selections = []
    for rank, i in enumerate(chosen, 1):
        previous = sum(cumulative)
        cumulative = [max(a, b) for a, b in zip(cumulative, reach[i])]
        selections.append({
            'rank': rank, 'lat': candidates[i]['lat'], 'lon': candidates[i]['lon'],
            'original_score': candidates[i].get('score'),
            'incremental_survey_access_pct': round(100 * (sum(cumulative) - previous) / total_weight, 2) if total_weight else None,
            'cumulative_survey_access_pct': round(100 * sum(cumulative) / total_weight, 2) if total_weight else None,
        })
    return {
        'status': 'experimental_geographic_proxy_only',
        'warning': 'This is not predicted radio coverage. It does not assess terrain, Fresnel clearance, RF link budget, site access or unsurveyed cells.',
        'target_count': len(targets), 'candidate_count': len(candidates),
        'selections': selections,
    }
