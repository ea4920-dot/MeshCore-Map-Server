"""Pure validation for the fixed, bounded UK C3 web planning preset.

No Flask imports, database access, terrain evaluation or request-side effects.
"""
from planning.repeater_planner import validate_plan_request

MAX_POOL = 6
HEIGHTS = (3, 5, 8, 10, 12)
GAINS = (3, 6)
MAX_REQUEST_BYTES = 32000
C3_MAX_AREA_KM2 = 10000
C3_MAX_SIDE_KM = 120
UK_FREQUENCY_MHZ = 869.618
UK_TX_POWER_DBM = 22
UK_FEEDER_LOSS_DB = 0.5
UK_RX_SENSITIVITY_DBM = -125


def validate_planner_request(document, validate_assessment):
    if not isinstance(document, dict) or set(document) != {'planning', 'assessment'}:
        raise ValueError('planning and assessment JSON objects are required')
    planning = validate_plan_request(document['planning'], max_area_km2=C3_MAX_AREA_KM2, max_side_km=C3_MAX_SIDE_KM)
    assessment = validate_assessment(document['assessment'])
    if assessment['boundary'] != planning['area']:
        raise ValueError('assessment boundary must match the planning area')
    if planning['candidate_height_m'] not in HEIGHTS:
        raise ValueError('maximum installation height must be one of 3, 5, 8, 10 or 12 m')
    if (planning['recommendation_count'] != 5 or planning['grid_size'] != 11 or
        planning['max_radius_km'] != 35 or planning['existing_height_m'] != 10):
        raise ValueError('unsupported planning parameters; use the simplified preset')
    proposed = assessment['proposed_repeater']['radio_profile']
    receiver = assessment['receiver_radio_profile']
    if (assessment['radio_frequency_mhz'] != UK_FREQUENCY_MHZ or
        planning['radio_frequency_mhz'] != UK_FREQUENCY_MHZ or
        proposed['transmit_power_dbm'] != UK_TX_POWER_DBM or
        proposed['transmit_antenna_gain_dbi'] not in GAINS or
        proposed['receive_antenna_gain_dbi'] not in GAINS or
        proposed['transmit_antenna_gain_dbi'] != proposed['receive_antenna_gain_dbi'] or
        proposed['transmit_system_loss_db'] != UK_FEEDER_LOSS_DB or
        proposed['receive_system_loss_db'] != UK_FEEDER_LOSS_DB or
        proposed['receiver_sensitivity_dbm'] != UK_RX_SENSITIVITY_DBM or
        receiver['transmit_power_dbm'] != UK_TX_POWER_DBM or
        receiver['transmit_antenna_gain_dbi'] != 3 or
        receiver['receive_antenna_gain_dbi'] != 3 or
        receiver['transmit_system_loss_db'] != UK_FEEDER_LOSS_DB or
        receiver['receive_system_loss_db'] != UK_FEEDER_LOSS_DB or
        receiver['receiver_sensitivity_dbm'] != UK_RX_SENSITIVITY_DBM or
        assessment['receiver_antenna_height_m'] != 2):
        raise ValueError('radio settings do not match the fixed UK planning preset')
    # The engine uses a common 1 km grid. Do not accept requests purporting
    # to set arbitrary computation sizes or radio configurations.
    return {'planning': document['planning'], 'assessment': document['assessment']}


