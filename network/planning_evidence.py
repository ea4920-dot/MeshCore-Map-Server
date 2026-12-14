"""Stage C3-B: conservative aggregate provenance of passive survey targets.

No claims of measured radio coverage, dead zones, or active repeaters.
This module does not modify ranking weights or the RF engine.
"""
from collections import Counter
from math import isfinite


def summarize_evidence_provenance(targets, survey, *, observation_scan_capped=False):
    """Produce non-identifying, descriptive evidence tiers from existing aggregates.

    Sessions on a target are a repetition indicator, not independent RF samples.
    A track-only cell is always uncertain, even with repeated survey sessions.
    """
    if not isinstance(targets, (list, tuple)) or not isinstance(survey, dict):
        raise ValueError('invalid evidence inputs')
    if len(targets) > 500:
        raise ValueError('survey target limit exceeded')
    counts = Counter()
    for target in targets:
        if not isinstance(target, dict):
            raise ValueError('invalid target')
        category = target.get('category')
        if category not in ('weak', 'uncertain_survey'):
            raise ValueError('unsupported target category')
        sessions = target.get('survey_sessions', 0)
        if isinstance(sessions, bool) or not isinstance(sessions, int) or sessions < 0:
            raise ValueError('invalid survey session count')
        weight = target.get('weight', 0)
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not isfinite(weight) or not 0 <= weight <= 1:
            raise ValueError('invalid target weight')
        counts[category] += 1
        counts[category + '_multi_session'] += sessions >= 2
    quality = survey.get('evidence_quality_score', 0)
    if isinstance(quality, bool) or not isinstance(quality, (int, float)) or not isfinite(quality) or not 0 <= quality <= 100:
        raise ValueError('invalid evidence quality score')
    packet_count = survey.get('packet_reception_count', 0)
    if isinstance(packet_count, bool) or not isinstance(packet_count, int) or packet_count < 0:
        raise ValueError('invalid packet count')
    if packet_count == 0 and not counts['weak']:
        level = 'no_packet_evidence'
    elif quality < 20 or observation_scan_capped:
        level = 'limited_or_capped'
    else:
        level = 'survey_supported'
    return {
        'schema': 'c3b_provenance_v1',
        'survey_evidence_level': level,
        'survey_quality_score': round(float(quality), 2),
        'observation_scan_capped': bool(observation_scan_capped),
        'packet_reception_count': packet_count,
        'weak_target_cells': counts['weak'],
        'weak_target_cells_multi_session': counts['weak_multi_session'],
        'track_only_uncertain_cells': counts['uncertain_survey'],
        'track_only_uncertain_cells_multi_session': counts['uncertain_survey_multi_session'],
        'existing_repeater_activity': 'not_verified_from_directory',
        'ranking_effect': 'none_diagnostics_only',
        'interpretation': (
            'Weak reception is evidence at sampled locations, not proof of an unsurveyed gap. '
            'Track-only cells remain unknown, even with repeated visits. '
            'Directory locations do not verify repeater activity or connectivity. '
            'The survey quality score is a heuristic, not a probability.'
        ),
    }
