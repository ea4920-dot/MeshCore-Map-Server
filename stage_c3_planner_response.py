"""Public C3 response shaping and advisory D4 context enrichment.

Never modifies RF rankings or scores. Context failures remain explicitly unknown.
"""
import sqlite3

from stage_c3_planner_policy import public_planner_budget


def prepare_public_report(report, *, area_limit_km2, frequency_mhz, tx_power_dbm):
    """Remove experimental payload and annotate bounded, unverified results."""
    report.pop('experiment', None)
    report['status'] = 'modelled_not_verified'
    report['planner_engine'] = 'C3'
    report['backhaul_assessment'] = 'not_assessed_in_web_request'
    report['recommendation_status'] = 'modelled_not_verified'
    report['area_limit_km2'] = area_limit_km2
    report['resource_policy'] = public_planner_budget()
    report['uk_radio_preset'] = {
        'frequency_mhz': frequency_mhz,
        'conducted_tx_power_dbm_assumed': tx_power_dbm,
    }
    return report


def attach_reception_context(report, *, database_path, area, assessor, logger):
    """Attach advisory D4 data, without changing site ranking or RF scores.

    An unavailable D4 scan is not evidence of missing reception.
    """
    try:
        if area is None:
            raise KeyError('area')
        context = assessor(database_path, area, report['recommendations'])
        annotations = context.pop('recommendations')
        if len(annotations) != len(report['recommendations']):
            raise ValueError('D4 annotation count mismatch')
        for site, annotation in zip(report['recommendations'], annotations):
            site['reception_context'] = annotation
        report['reception_context_summary'] = context
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
        logger.warning('D4 contextual reception evidence unavailable', exc_info=True)
        report['reception_context_summary'] = {
            'status': 'unavailable',
            'limitations': [
                'Contextual reception evidence could not be assessed; no inference of RF absence.'
            ],
        }
        for site in report['recommendations']:
            site['reception_context'] = {
                'evidence_quality': 'unavailable',
                'reason': 'contextual_evidence_unavailable',
                'candidate_rf_verified': False,
            }
    return report
