"""Bounded Stage B2 runner for *existing* coverage-assessment calculations.

Call with the already validated assessment settings and a shortlist from the
legacy planner. The caller owns terrain datasets, shared budget/deadline, and
request-scoped existing-state cache. No RF or terrain maths is duplicated.

This module does not add an HTTP route or change production ranking.
"""
from copy import deepcopy
from math import isfinite

from planning.area_coverage_adapter import rank_assessed_candidates

MAX_SHORTLIST = 5


def _candidate(site):
    if not isinstance(site, dict):
        raise ValueError('candidate must be an object')
    identifier = site.get('candidate_id')
    if not isinstance(identifier, str) or not identifier.strip() or len(identifier) > 128:
        raise ValueError('candidate_id must be a nonempty string of at most 128 characters')
    coordinates = site.get('coordinates')
    if not isinstance(coordinates, (list, tuple)) or len(coordinates) != 2:
        raise ValueError('candidate coordinates must be latitude, longitude')
    lat, lon = coordinates
    if (any(isinstance(x, bool) or not isinstance(x, (int, float)) or not isfinite(x) for x in (lat, lon))
            or not (-90 <= lat <= 90 and -180 <= lon <= 180)):
        raise ValueError('invalid candidate coordinates')
    height = site.get('antenna_height_m')
    if isinstance(height, bool) or not isinstance(height, (int, float)) or not isfinite(height) or not 0 <= height <= 1000:
        raise ValueError('invalid candidate antenna height')
    profile = site.get('radio_profile')
    if profile is not None and not isinstance(profile, dict):
        raise ValueError('candidate radio profile must be a mapping or None')
    return identifier, (float(lat), float(lon)), float(height), profile


def assess_and_rank_shortlist(assessment_settings, shortlist, assess_fn, *,
                              shared_kwargs=None, count=5, per_candidate_path_limit=None, survey_targets=None):
    """Assess up to five proposed sites with an injected existing assessment runner.

    ``assess_fn`` is e.g. ``app.run_coverage_assessment``. Its request object
    must already have been validated by ``validate_coverage_assessment_request``
    in the caller. ``shared_kwargs`` may include pre-opened datasets, shared
    terrain budget/deadline and existing_state_cache. Caller closes datasets.

    Incomplete results are retained for diagnostics but excluded by the adapter.
    Calculation errors propagate; they are not disguised as poor coverage.
    """
    if not isinstance(assessment_settings, dict) or not callable(assess_fn):
        raise ValueError('validated assessment settings and callable assessment runner required')
    if not isinstance(shortlist, (list, tuple)) or not 1 <= len(shortlist) <= MAX_SHORTLIST:
        raise ValueError('shortlist must contain 1..5 candidates')
    if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= 5:
        raise ValueError('count must be 1..5')
    if per_candidate_path_limit is not None and (not isinstance(per_candidate_path_limit, int)
        or isinstance(per_candidate_path_limit, bool) or per_candidate_path_limit <= 0):
        raise ValueError('invalid per-candidate path limit')
    if shared_kwargs is None:
        shared_kwargs = {}
    if not isinstance(shared_kwargs, dict):
        raise ValueError('shared_kwargs must be a mapping')
    # Do not permit caller to overwrite per-site request via keyword arguments.
    if 'assessment_request' in shared_kwargs:
        raise ValueError('assessment_request cannot be supplied in shared_kwargs')
    parsed = [_candidate(site) for site in shortlist]
    ids = [item[0] for item in parsed]
    if len(set(ids)) != len(ids):
        raise ValueError('duplicate candidate ID')
    assessments = []
    legacy_scores = {}
    for original, (identifier, coordinates, height, profile) in zip(shortlist, parsed):
        request = deepcopy(assessment_settings)
        request['proposed_repeater'] = {
            'coordinates': coordinates,
            'antenna_height_m': height,
            'radio_profile': deepcopy(profile),
        }
        if per_candidate_path_limit is not None:
            request['max_path_evaluations'] = per_candidate_path_limit
        result = assess_fn(request, **shared_kwargs)
        if not isinstance(result, dict):
            raise ValueError('assessment runner returned no result')
        assessments.append({'candidate_id': identifier, 'coordinates': list(coordinates), 'assessment': result})
        if 'legacy_score' in original:
            legacy_scores[identifier] = original['legacy_score']
    comparison = {'candidates': assessments}
    ranking = rank_assessed_candidates(comparison, legacy_scores, count=count, survey_targets=survey_targets)
    return {
        'result_type': 'stage_b_experimental_assessed_shortlist',
        'comparison': comparison,
        'ranking': ranking,
        'note': 'No live network activity or backhaul is verified. Individual-site ranking only; Stage C will evaluate combinations.',
    }
