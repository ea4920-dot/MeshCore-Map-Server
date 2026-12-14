"""Stage B experimental evidence-aware candidate selection.

Consumes already-computed terrain/RF coverage cell states and separately screened
backhaul evidence. Does not calculate RF paths, assert activity or alter legacy ranks.
All area weights must be supplied by the existing geographical grid engine.
"""
from math import isfinite

VALID_STATES = frozenset({'pass', 'fail', 'unknown', 'unassessed'})
BACKHAUL_STATES = frozenset({'screened_clear', 'screened_blocked', 'unknown', 'unassessed'})
MAX_SITES = 441
MAX_CELLS = 2500


def _number(value, label, low=0):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value < low:
        raise ValueError(f'{label} must be finite and at least {low}')
    return float(value)


def select_evidence_aware_sites(candidates, cells, count=5):
    """Rank site options by independently modelled *additional* local pass area.

    cells: [{id, area_m2, existing_state, priority_weight}].
      priority_weight: nonnegative measured weak-area importance, default 1.
      Existing 'unknown'/'unassessed' never becomes a confirmed failure.
    candidates: [{id, lat, lon, legacy_score, backhaul_state,
                  cell_states: {cell_id: 'pass'|'fail'|'unknown'|'unassessed'}}].
    No claims of verified connectivity. No multi-site optimisation (Stage C).
    """
    if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= 5:
        raise ValueError('count must be 1..5')
    if len(candidates) > MAX_SITES or len(cells) > MAX_CELLS:
        raise ValueError('bounded computation limit exceeded')
    cell_map = {}
    for cell in cells:
        key = cell['id']
        if key in cell_map:
            raise ValueError('duplicate cell id')
        state = cell['existing_state']
        if state not in VALID_STATES:
            raise ValueError('invalid existing cell state')
        cell_map[key] = (_number(cell['area_m2'], 'area_m2'), state,
                         _number(cell.get('priority_weight', 1), 'priority_weight'))
    results = []
    seen = set()
    for site in candidates:
        key = site['id']
        if key in seen:
            raise ValueError('duplicate candidate id')
        seen.add(key)
        backhaul = site.get('backhaul_state', 'unknown')
        if backhaul not in BACKHAUL_STATES:
            raise ValueError('invalid backhaul state')
        states = site.get('cell_states', {})
        if set(states) - cell_map.keys():
            raise ValueError('candidate references unknown cell')
        if any(state not in VALID_STATES for state in states.values()):
            raise ValueError('invalid candidate cell state')
        additional = overlap = possible = unresolved = weighted_additional = 0.0
        local_pass = weighted_local_pass = 0.0
        for cell_id, (area, existing, priority) in cell_map.items():
            proposed = states.get(cell_id, 'unassessed')
            if proposed == 'pass':
                local_pass += area
                weighted_local_pass += area * priority
                if existing == 'fail':
                    additional += area
                    weighted_additional += area * priority
                elif existing == 'pass':
                    overlap += area
                else:
                    possible += area
            elif proposed in ('unknown', 'unassessed'):
                unresolved += area
        # Backhaul is a separate condition, never a multiplier masquerading as probability.
        results.append({
            'id': key, 'lat': site.get('lat'), 'lon': site.get('lon'),
            'legacy_score': site.get('legacy_score'),
            'backhaul_state': backhaul,
            'additional_local_area_m2': additional,
            'local_pass_area_m2': local_pass,
            'weighted_local_pass_area_m2': weighted_local_pass,
            'weighted_weak_area_gain_m2': weighted_additional,
            'existing_overlap_area_m2': overlap,
            'candidate_pass_over_unknown_area_m2': possible,
            'candidate_unresolved_area_m2': unresolved,
            'conditional_network_gain_area_m2': additional if backhaul == 'screened_clear' else None,
            'network_gain_is_verified': False,
        })
    # Rank definite local coverage gain first. Backhaul screening is a
    # secondary indicator, not proof of connectivity or repeater activity.
    priority = {'screened_clear': 0, 'unknown': 1, 'unassessed': 1, 'screened_blocked': 2}
    results.sort(key=lambda r: (
        -r['weighted_weak_area_gain_m2'],
        -r['additional_local_area_m2'],
        -r['weighted_local_pass_area_m2'],
        -r['local_pass_area_m2'],
        priority[r['backhaul_state']],
        str(r['id']),
    ))
    # Stage B4.7: describe diversity relative to higher-ranked alternatives.
    # This is not combined-network coverage or multi-site optimisation.
    covered_by_higher = set()
    states_by_id = {site['id']: site.get('cell_states', {}) for site in candidates}

    for result in results:
        passing = {
            cell_id for cell_id, state
            in states_by_id[result['id']].items()
            if state == 'pass'
        }

        shared = passing & covered_by_higher
        distinct = passing - covered_by_higher

        shared_area = sum(cell_map[key][0] for key in shared)
        distinct_area = sum(cell_map[key][0] for key in distinct)
        weighted_distinct = sum(
            cell_map[key][0] * cell_map[key][2]
            for key in distinct
        )

        result['shared_with_higher_ranked_area_m2'] = shared_area
        result['distinct_from_higher_ranked_area_m2'] = distinct_area
        result['weighted_distinct_area_m2'] = weighted_distinct
        result['diversity_reference'] = 'higher_ranked_individual_sites'
        result['diversity_is_network_gain'] = False

        covered_by_higher.update(passing)

    return {
        'status': 'stage_b_experimental_individual_site_evidence',
        'note': 'Predicted local coverage only. Screened-clear backhaul is not verified activity or connectivity. Unknown existing coverage is not failure. Sites are ranked individually; combination optimisation is Stage C.',
        'evaluated_candidates': len(results), 'evaluated_cells': len(cells),
        'ranked': results[:count],
    }
