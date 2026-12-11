"""C3-H experimental, read-only evidence and candidate-path diagnostics.

No network activity or successful communication is inferred.  This module does
not change the public planner, make database writes, or initiate radio traffic.
"""
from math import isfinite


VALID_PATH_STATES = frozenset({
    'terrain_clear', 'terrain_blocked', 'terrain_unavailable', 'unassessed',
    'screened_clear', 'screened_blocked', 'unknown',
})


def _nonnegative_int(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f'{label} must be a nonnegative integer')
    return value


def classify_directory_evidence(directory_repeaters, observed_summary, *, max_repeaters=10000):
    """Classify evidence strength, not current activity or transmitter identity.

    observed_summary is the result of repeater_planner.summarize_observed_repeaters.
    A summary capped to 50 entries cannot establish absence for omitted repeaters.
    """
    if not isinstance(directory_repeaters, list) or len(directory_repeaters) > max_repeaters:
        raise ValueError('invalid or excessive repeater directory')
    if not isinstance(observed_summary, dict):
        raise ValueError('observed summary required')
    observations = observed_summary.get('repeaters', [])
    if not isinstance(observations, list):
        raise ValueError('invalid observed repeater list')
    partial = bool(observed_summary.get('scan_capped', False) or
                   observed_summary.get('omitted_repeater_count', 0))
    by_key = {}
    for item in observations:
        if not isinstance(item, dict) or not isinstance(item.get('public_key'), str):
            raise ValueError('invalid repeater observation')
        key = item['public_key'].lower()
        if key in by_key:
            raise ValueError('duplicate observed repeater')
        n = _nonnegative_int(item.get('unique_last_hop_observations'), 'observations')
        sessions = _nonnegative_int(item.get('survey_sessions'), 'sessions')
        if sessions > n:
            raise ValueError('sessions cannot exceed observations')
        by_key[key] = (n, sessions)
    result = []
    seen = set()
    for item in directory_repeaters:
        if not isinstance(item, dict) or not isinstance(item.get('public_key'), str) or not item['public_key']:
            raise ValueError('invalid directory repeater')
        key = item['public_key'].lower()
        if key in seen:
            raise ValueError('duplicate directory repeater')
        seen.add(key)
        n, sessions = by_key.get(key, (0, 0))
        if n == 0:
            tier = 'unresolved_partial_scan' if partial else 'directory_only_no_match_in_scan'
        elif sessions >= 2 and n >= 2:
            tier = 'repeated_probabilistic_last_hop_evidence'
        else:
            tier = 'limited_probabilistic_last_hop_evidence'
        result.append({
            'public_key': item['public_key'], 'name': item.get('name') or 'Unnamed repeater',
            'evidence_tier': tier, 'unique_last_hop_observations': n,
            'survey_sessions': sessions, 'activity_verified': False,
            'transmitter_identity_verified': False,
        })
    return {
        'repeaters': result, 'scan_partial': partial,
        'interpretation': 'Last-hop hash matches are probabilistic and historical; no tier verifies current activity or a candidate backhaul link.',
    }


def assess_candidate_paths(candidate, connections, repeater_evidence):
    """Annotate already-screened paths without treating terrain LOS as connectivity.

    Does not perform RF assessment. The caller must supply real existing path
    results and cannot turn unknown, missing or unassessed paths into passes.
    """
    if not isinstance(candidate, dict) or not isinstance(connections, list) or not isinstance(repeater_evidence, dict):
        raise ValueError('invalid path assessment inputs')
    if len(connections) > 10000:
        raise ValueError('too many connections')
    records = repeater_evidence.get('repeaters', [])
    by_key = {r['public_key'].lower(): r for r in records}
    annotated = []
    for path in connections:
        if not isinstance(path, dict):
            raise ValueError('invalid connection')
        state = path.get('status', 'unknown')
        if state not in VALID_PATH_STATES:
            raise ValueError('invalid terrain path status')
        key = path.get('public_key') or path.get('repeater_public_key')
        if key is not None and not isinstance(key, str):
            raise ValueError('invalid repeater key')
        evidence = by_key.get((key or '').lower())
        # A clear terrain path is only a candidate for later link-budget and
        # on-air verification, never evidence of a working backhaul.
        plausible = state in ('terrain_clear', 'screened_clear')
        annotated.append({
            'public_key': key, 'terrain_status': state,
            'repeater_evidence_tier': evidence['evidence_tier'] if evidence else 'unresolved',
            'terrain_path_plausible': plausible,
            'candidate_backhaul_verified': False,
            'repeater_activity_verified': False,
            'requires_rf_and_field_verification': True,
        })
    return {
        'candidate_id': candidate.get('id'), 'paths': annotated,
        'terrain_plausible_path_count': sum(p['terrain_path_plausible'] for p in annotated),
        'backhaul_state': 'unknown_unverified',
        'interpretation': 'Terrain visibility and historical route-hash evidence do not verify a live MeshCore backhaul.',
    }
