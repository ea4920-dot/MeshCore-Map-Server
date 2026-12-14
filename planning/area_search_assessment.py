"""Stage B3 checkpoint 2: assess independently explored sites using existing RF engine.

No new propagation model, HTTP endpoint, or UI change. The injected assessment
function is the existing validated run_coverage_assessment; caller owns resources.
"""
from math import isfinite

from planning.area_search import geographic_exploration
from planning.area_assessment_runner import assess_and_rank_shortlist



def summarize_site_screening(assessment):
    """Aggregate local RF states; no raw cells, paths or geometry in API response."""
    valid = ('pass', 'fail', 'unknown', 'unassessed')
    states = {state: 0 for state in valid}
    area = {state: 0.0 for state in valid}
    cells = assessment.get('cells') or []
    for cell in cells:
        state = cell.get('proposed_local_state')
        if state not in states:
            raise ValueError('unexpected proposed local RF cell state')
        states[state] += 1
        cell_area = cell.get('area_m2')
        if isinstance(cell_area, (float, int)) and not isinstance(cell_area, bool) and 0 <= cell_area < float('inf'):
            area[state] += cell_area
    complete = (assessment.get('status') == 'available' and
                (assessment.get('computation_limits') or {}).get('status') == 'not_reached')
    if not complete:
        conclusion = 'incomplete_assessment'
    elif not cells:
        conclusion = 'no_assessment_cells'
    elif states['pass']:
        conclusion = 'modelled_local_pass_present'
    elif states['unknown'] or states['unassessed']:
        conclusion = 'no_pass_with_unresolved_cells'
    else:
        conclusion = 'all_sampled_cells_modelled_fail'
    return {'proposed_cell_counts': states, 'proposed_area_m2': area,
            'interpretation': conclusion, 'assessment_complete': complete}

def _height(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or not 0 <= value <= 1000:
        raise ValueError('candidate antenna height must be finite and between 0 and 1000 m')
    return float(value)


def assess_explored_locations(planning_request, targets, directory_repeaters,
                              assessment_settings, assess_fn, *, antenna_height_m,
                              radio_profile=None, shared_kwargs=None, count=5,
                              min_separation_km=1.0, per_candidate_path_limit=None):
    """Explore up to five NEW grid sites, then assess using the existing engine.

    The supplied assessment_settings must be validated by the caller, including
    explicit active-network assumptions. Directory repeater positions used for
    geographic preselection do NOT become active network members.

    Results are individual-site estimates. Partial candidates remain excluded by
    the existing adapter. The caller owns terrain datasets, budgets and deadline.
    """
    height = _height(antenna_height_m)
    if radio_profile is not None and not isinstance(radio_profile, dict):
        raise ValueError('radio_profile must be a mapping or None')
    if not isinstance(assessment_settings, dict):
        raise ValueError('assessment_settings must be validated mapping')
    if not callable(assess_fn):
        raise ValueError('assess_fn must be callable')
    exploration = geographic_exploration(
        planning_request, targets, directory_repeaters,
        limit=count, min_separation_km=min_separation_km,
    )
    sites = [
        {'candidate_id': item['id'], 'coordinates': [item['lat'], item['lon']],
         'antenna_height_m': height, 'radio_profile': radio_profile}
        for item in exploration['shortlist']
    ]
    if not sites:
        return {'status': 'no_explored_sites', 'exploration': exploration,
                'ranking': {'ranked': [], 'excluded': [], 'assessed_candidate_count': 0},
                'assessments': [], 'note': 'No locations available for RF assessment.'}
    assessed = assess_and_rank_shortlist(
        assessment_settings, sites, assess_fn,
        shared_kwargs=shared_kwargs, count=count,
        per_candidate_path_limit=per_candidate_path_limit,
        survey_targets=targets,
    )
    # Do not return raw per-cell data to the browser in a future endpoint.
    comparison = assessed['comparison']
    diagnostics = [
        {'candidate_id': item['candidate_id'],
         'assessment_status': item['assessment'].get('status'),
         'computation_limit_status': (item['assessment'].get('computation_limits') or {}).get('status'),
         'cell_count': len(item['assessment'].get('cells') or []),
         'screening': summarize_site_screening(item['assessment'])}
        for item in comparison['candidates']
    ]
    return {
        'status': assessed['ranking']['status'],
        'exploration': exploration,
        'ranking': assessed['ranking'],
        'assessments': diagnostics,
        'note': 'Geographic preselection followed by existing RF assessment; backhaul and active-network status remain conditional.',
    }
