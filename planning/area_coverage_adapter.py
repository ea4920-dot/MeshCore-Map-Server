"""Adapt the existing geographical coverage comparison response for Stage B.

No RF calculations are performed here. Only fully completed assessments are
eligible for evidence-based ranking; partial assessments are reported separately.
"""
from math import isclose
from planning.area_site_selection import select_evidence_aware_sites
from planning.area_evidence_weights import assign_evidence_weights

MAX_CANDIDATES = 5
MAX_CELLS = 2500


def rank_assessed_candidates(comparison, legacy_scores=None, count=5, *, survey_targets=None):
    if not isinstance(comparison, dict) or not isinstance(comparison.get('candidates'), list):
        raise ValueError('expected coverage comparison response with candidates')
    entries = comparison['candidates']
    if len(entries) > MAX_CANDIDATES:
        raise ValueError('candidate comparison exceeds supported limit')
    if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= 5:
        raise ValueError('count must be 1..5')
    if legacy_scores is None:
        legacy_scores = {}
    if not isinstance(legacy_scores, dict):
        raise ValueError('legacy_scores must be a mapping')
    excluded = []
    candidates = []
    reference = None
    cells = None
    seen_ids = set()
    for entry in entries:
        cid = entry.get('candidate_id')
        if not isinstance(cid, str) or not cid or cid in seen_ids:
            raise ValueError('missing or duplicate candidate ID')
        seen_ids.add(cid)
        result = entry.get('assessment')
        if not isinstance(result, dict):
            raise ValueError('candidate assessment missing')
        limits = result.get('computation_limits') or {}
        raw_cells = result.get('cells')
        if (limits.get('status') != 'not_reached' or result.get('status') != 'available'
                or not isinstance(raw_cells, list) or not raw_cells):
            excluded.append({'candidate_id': cid, 'reason': 'incomplete_or_missing_assessment',
                             'assessment_status': result.get('status'),
                             'computation_limit_status': limits.get('status'),
                             'cell_count': len(raw_cells) if isinstance(raw_cells, list) else None})
            continue
        if len(raw_cells) > MAX_CELLS:
            raise ValueError('coverage grid exceeds supported cell limit')
        indexed = {}
        for cell in raw_cells:
            key = cell['cell_id']
            if key in indexed:
                raise ValueError('duplicate coverage cell ID')
            indexed[key] = cell
        if reference is None:
            reference = set(indexed)
            cells = [{'id': key, 'area_m2': cell['area_m2'],
                      'existing_state': cell['existing_state']}
                     for key, cell in indexed.items()]
        else:
            if set(indexed) != reference:
                raise ValueError('candidate coverage grids do not match')
            base = {c['id']: c for c in cells}
            for key, cell in indexed.items():
                original = base[key]
                if (cell['existing_state'] != original['existing_state']
                    or not isclose(cell['area_m2'], original['area_m2'], rel_tol=1e-9, abs_tol=0.01)):
                    raise ValueError('candidate baseline coverage differs')
        raw_backhaul = (result.get('candidate_backhaul') or {}).get('state')
        backhaul = {'pass': 'screened_clear', 'fail': 'screened_blocked',
                    'unknown': 'unknown', 'unassessed': 'unassessed'}.get(raw_backhaul)
        if backhaul is None:
            raise ValueError('invalid candidate backhaul state')
        coords = entry.get('coordinates') or [None, None]
        candidates.append({'id': cid, 'lat': coords[0], 'lon': coords[1],
                           'legacy_score': legacy_scores.get(cid),
                           'backhaul_state': backhaul,
                           'cell_states': {key: cell['proposed_local_state'] for key, cell in indexed.items()}})
    if not candidates:
        return {'status': 'no_complete_assessments', 'ranked': [],
                'excluded': excluded, 'assessed_candidate_count': 0,
                'note': 'No completed cell-level coverage assessments available for ranking.'}
    if survey_targets is not None:
        multipliers, diagnostics = assign_evidence_weights(
            list(next(entry['assessment']['cells'] for entry in entries
                      if entry['candidate_id'] == candidates[0]['id'])), survey_targets)
        for cell in cells:
            cell['priority_weight'] = multipliers[cell['id']]
    else:
        diagnostics = {'method': 'neutral_no_survey_targets', 'target_count': 0,
                       'matched_target_count': 0, 'unmatched_target_count': 0,
                       'weighted_cell_count': 0}
    ranked = select_evidence_aware_sites(candidates, cells, count=count)
    ranked['survey_weighting'] = diagnostics
    ranked['excluded'] = excluded
    ranked['assessed_candidate_count'] = len(candidates)
    ranked['note'] += ' Incomplete candidate assessments are excluded, not treated as failures.'
    return ranked
