"""C3-N diagnostic-only omni antenna comparison using existing RF link budgets.

No terrain re-run, no claims about actual radiation patterns or field reception.
"""
from math import isfinite


def _number(value, label):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError(f'invalid {label}')
    return float(value)


def compare_gain(report, *, gains=(3.0, 6.0), feeder_loss_db=0.5):
    """Compare candidate antenna options while holding existing repeater fixed.

    Existing bidirectional margins are adjusted by the difference in candidate
    nominal gain and candidate system loss only. Valid for the idealised
    isotropic-gain link-budget arithmetic; not a new propagation prediction.
    """
    loss = _number(feeder_loss_db, 'feeder loss')
    if not 0 <= loss <= 30:
        raise ValueError('feeder loss outside permitted range')
    if not isinstance(gains, (tuple, list)) or not gains or len(gains) > 8:
        raise ValueError('invalid gains')
    checked = []
    for gain in gains:
        gain = _number(gain, 'antenna gain')
        if not -20 <= gain <= 30 or gain in checked:
            raise ValueError('invalid or duplicate gain')
        checked.append(gain)
    if not isinstance(report, dict) or not isinstance(report.get('backhaul_diagnostics'), dict):
        raise ValueError('C3-M report must include backhaul_diagnostics; rerun with --with-backhaul')
    sites = report['backhaul_diagnostics'].get('sites')
    if not isinstance(sites, list):
        raise ValueError('missing backhaul sites')
    output = []
    for site in sites:
        paths = site.get('paths', [])
        if not isinstance(paths, list):
            raise ValueError('invalid paths')
        choices = []
        for gain in checked:
            summaries = []
            for path in paths:
                rf = path.get('rf_diagnostics') or {}
                base = rf.get('radio_parameters') or {}
                candidate = base.get('candidate') or {}
                record = {'repeater': path.get('name'), 'public_key': path.get('public_key'), 'terrain_status': path.get('terrain_status'),
                          'fresnel_status': path.get('fresnel_status'),
                          'evidence_tier': path.get('repeater_evidence_tier'),
                          'rf_status': rf.get('status'), 'minimum_margin_db': None,
                          'screened_plausible': False}
                if rf.get('status') == 'calculated':
                    old_gain = _number(candidate.get('antenna_gain_dbi'), 'original candidate gain')
                    old_loss = _number(candidate.get('system_loss_db'), 'original candidate loss')
                    delta = gain - old_gain + old_loss - loss
                    forward = rf.get('candidate_to_repeater') or {}
                    reverse = rf.get('repeater_to_candidate') or {}
                    fmargin = _number(forward.get('link_margin_db'), 'forward margin') + delta
                    rmargin = _number(reverse.get('link_margin_db'), 'reverse margin') + delta
                    margin = min(fmargin, rmargin)
                    record.update(minimum_margin_db=round(margin, 4),
                                  screened_plausible=(margin >= rf['required_link_margin_db'] if rf.get('propagation_model') == 'crc_p1812' else path.get('terrain_status') == 'terrain_clear'
                                     and path.get('fresnel_status') == 'sufficient_fresnel_clearance'
                                     and margin >= 0))
                summaries.append(record)
            choices.append({'gain_dbi': gain, 'candidate_feeder_loss_db': loss,
                            'screened_path_count': sum(p['screened_plausible'] for p in summaries),
                            'paths': summaries})
        output.append({'site_id': site.get('id'), 'height_m': site.get('height_m'),
                       'options': choices})
    return {'experiment': 'C3-N nominal omni gain comparison', 'status': 'experimental_only',
            'sites': output, 'limitations': [
                'Only candidate antenna gain and candidate feeder loss change; existing repeater profile is fixed.',
                'Reuses existing terrain and Fresnel results at the selected height.',
                'Nominal dBi assumes idealised gain toward the other endpoint; real vertical radiation patterns are not modelled.',
                'Local RF coverage and site ranking are NOT recalculated for 3 dBi versus 6 dBi.',
                'Positive free-space margin is not proof of usable or verified MeshCore connectivity.',
                'Feeder loss is an assumption, not a measured value.']}
