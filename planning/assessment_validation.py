"""Request validation shared by coverage and planning endpoints."""
import math
from planning.repeater_planner import PlanningLimitError
from rf.coverage_assessment import MAX_ASSESSMENT_CELLS, MAX_PATH_EVALUATIONS, MAX_EXISTING_REPEATERS

MAX_COVERAGE_COMPARISON_CANDIDATES = 5
MAX_COVERAGE_COMPARISON_PATH_EVALUATIONS = MAX_PATH_EVALUATIONS
ASSESSMENT_RADIO_FIELDS = frozenset({
    'transmit_power_dbm',
    'transmit_antenna_gain_dbi',
    'receive_antenna_gain_dbi',
    'transmit_system_loss_db',
    'receive_system_loss_db',
    'receiver_sensitivity_dbm',
})


def _assessment_number(value, name, minimum=None, maximum=None, optional=False):
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{name} must be a finite number')
    try:
        value = float(value)
    except OverflowError:
        raise ValueError(f'{name} must be a finite number') from None
    if (
        not math.isfinite(value)
        or (minimum is not None and value < minimum)
        or (maximum is not None and value > maximum)
    ):
        raise ValueError(f'{name} is outside the supported range')
    return value


def _validate_assessment_radio_profile(profile, name):
    if profile is None:
        return None
    if not isinstance(profile, dict) or set(profile) - ASSESSMENT_RADIO_FIELDS:
        raise ValueError(f'{name} must contain supported radio fields only')
    bounds = {
        'transmit_power_dbm': (-100, 100),
        'transmit_antenna_gain_dbi': (-100, 100),
        'receive_antenna_gain_dbi': (-100, 100),
        'transmit_system_loss_db': (0, 200),
        'receive_system_loss_db': (0, 200),
        'receiver_sensitivity_dbm': (-250, 100),
    }
    return {
        field: _assessment_number(
            value, f'{name}.{field}', minimum=bounds[field][0], maximum=bounds[field][1]
        )
        for field, value in profile.items()
    }


def validate_coverage_assessment_request(document):
    if not isinstance(document, dict):
        raise ValueError('Expected JSON object')
    allowed = {
        'boundary',
        'cell_size_m',
        'active_repeater_ids',
        'existing_antenna_height_m',
        'existing_radio_profiles',
        'proposed_repeater',
        'receiver_radio_profile',
        'receiver_antenna_height_m',
        'radio_frequency_mhz',
        'fresnel_clearance_fraction',
        'required_link_margin_db',
        'direction',
        'dem_resolution_m',
        'max_cells',
        'max_path_evaluations',
    }
    if set(document) - allowed:
        raise ValueError('Request contains unsupported coverage assessment options')
    required = (
        'boundary',
        'cell_size_m',
        'proposed_repeater',
        'receiver_antenna_height_m',
        'radio_frequency_mhz',
        'fresnel_clearance_fraction',
        'required_link_margin_db',
    )
    if any(field not in document for field in required):
        raise ValueError('Request is missing required coverage assessment settings')
    if not isinstance(document['boundary'], (dict, list)):
        raise ValueError('boundary must be a bounding area or polygon')

    active_ids = document.get('active_repeater_ids')
    if active_ids is not None:
        if not isinstance(active_ids, list):
            raise ValueError('active_repeater_ids must be an array or null')
        if len(active_ids) > MAX_EXISTING_REPEATERS:
            raise PlanningLimitError(
                f'active_repeater_ids is limited to {MAX_EXISTING_REPEATERS} entries'
            )
        if any(
            not isinstance(key, str)
            or len(key) != 64
            or any(character not in '0123456789abcdef' for character in key)
            for key in active_ids
        ):
            raise ValueError(
                'active_repeater_ids must contain 64-character lowercase public keys'
            )
        if len(set(active_ids)) != len(active_ids):
            raise ValueError('active_repeater_ids must not contain duplicates')

    existing_height = _assessment_number(
        document.get('existing_antenna_height_m'),
        'existing_antenna_height_m',
        minimum=0,
        maximum=1000,
        optional=not active_ids,
    )
    if active_ids:
        if 'existing_antenna_height_m' not in document:
            raise ValueError(
                'existing_antenna_height_m is required for selected active repeaters'
            )

    raw_profiles = document.get('existing_radio_profiles', {})
    if not isinstance(raw_profiles, dict):
        raise ValueError('existing_radio_profiles must be an object')
    if len(raw_profiles) > MAX_EXISTING_REPEATERS:
        raise PlanningLimitError(
            f'existing_radio_profiles is limited to {MAX_EXISTING_REPEATERS} entries'
        )
    if active_ids is None and raw_profiles:
        raise ValueError(
            'existing_radio_profiles require an explicit active repeater scenario'
        )
    if active_ids is not None and set(raw_profiles) - set(active_ids):
        raise ValueError(
            'existing_radio_profiles may only configure selected active repeaters'
        )
    profiles = {
        key: _validate_assessment_radio_profile(
            profile, f'existing_radio_profiles.{key}'
        )
        for key, profile in raw_profiles.items()
    }

    proposed = document['proposed_repeater']
    if not isinstance(proposed, dict):
        raise ValueError('proposed_repeater must be an object')
    if set(proposed) - {'coordinates', 'antenna_height_m', 'radio_profile'}:
        raise ValueError('proposed_repeater contains unsupported fields')
    if 'coordinates' not in proposed or 'antenna_height_m' not in proposed:
        raise ValueError(
            'proposed_repeater must contain coordinates and antenna_height_m'
        )
    proposed = {
        'coordinates': proposed['coordinates'],
        'antenna_height_m': _assessment_number(
            proposed['antenna_height_m'],
            'proposed_repeater.antenna_height_m',
            minimum=0,
            maximum=1000,
        ),
        'radio_profile': _validate_assessment_radio_profile(
            proposed.get('radio_profile'), 'proposed_repeater.radio_profile'
        ),
    }
    receiver_profile = _validate_assessment_radio_profile(
        document.get('receiver_radio_profile'), 'receiver_radio_profile'
    )
    receiver_height = _assessment_number(
        document['receiver_antenna_height_m'],
        'receiver_antenna_height_m',
        minimum=0,
        maximum=1000,
    )
    frequency = _assessment_number(
        document['radio_frequency_mhz'],
        'radio_frequency_mhz',
        minimum=0.1,
        maximum=100_000,
        optional=True,
    )
    fresnel_fraction = _assessment_number(
        document['fresnel_clearance_fraction'],
        'fresnel_clearance_fraction',
        minimum=0,
        maximum=1,
        optional=True,
    )
    margin = _assessment_number(
        document['required_link_margin_db'],
        'required_link_margin_db',
        minimum=-200,
        maximum=200,
        optional=True,
    )
    direction = document.get('direction', 'bidirectional')
    if direction not in (
        'transmitter_to_receiver',
        'receiver_to_transmitter',
        'bidirectional',
    ):
        raise ValueError('direction is not supported')

    max_cells = document.get('max_cells', MAX_ASSESSMENT_CELLS)
    if (
        isinstance(max_cells, bool)
        or not isinstance(max_cells, int)
        or not 1 <= max_cells <= MAX_ASSESSMENT_CELLS
    ):
        raise PlanningLimitError(
            f'max_cells must be an integer between 1 and {MAX_ASSESSMENT_CELLS}'
        )
    max_paths = document.get('max_path_evaluations', MAX_PATH_EVALUATIONS)
    if (
        isinstance(max_paths, bool)
        or not isinstance(max_paths, int)
        or not 1 <= max_paths <= MAX_PATH_EVALUATIONS
    ):
        raise PlanningLimitError(
            f'max_path_evaluations must be an integer between 1 and {MAX_PATH_EVALUATIONS}'
        )
    return {
        'boundary': document['boundary'],
        'cell_size_m': _assessment_number(
            document['cell_size_m'],
            'cell_size_m',
            minimum=0,
            maximum=10_000_000,
        ),
        'active_repeater_ids': active_ids,
        'existing_antenna_height_m': existing_height,
        'existing_radio_profiles': profiles,
        'proposed_repeater': proposed,
        'receiver_radio_profile': receiver_profile,
        'receiver_antenna_height_m': receiver_height,
        'radio_frequency_mhz': frequency,
        'fresnel_clearance_fraction': fresnel_fraction,
        'required_link_margin_db': margin,
        'direction': direction,
        'dem_resolution_m': (
            _assessment_number(
                document['dem_resolution_m'],
                'dem_resolution_m',
                minimum=0,
            )
            if document.get('dem_resolution_m') is not None
            else None
        ),
        'max_cells': max_cells,
        'max_path_evaluations': max_paths,
    }


def validate_planner_coverage_request(document, plan_request):
    if document is None:
        return None
    if not isinstance(document, dict) or set(document) != {'candidate', 'settings'}:
        raise ValueError(
            'coverage_assessment must contain candidate and settings objects'
        )
    candidate = document['candidate']
    if not isinstance(candidate, dict) or set(candidate) - {
        'lat',
        'lon',
        'radio_profile',
    }:
        raise ValueError(
            'coverage_assessment.candidate must contain lat, lon, and optional radio_profile'
        )
    if 'lat' not in candidate or 'lon' not in candidate:
        raise ValueError(
            'coverage_assessment.candidate must contain lat and lon'
        )
    latitude = _assessment_number(
        candidate['lat'], 'coverage_assessment.candidate.lat', -90, 90
    )
    longitude = _assessment_number(
        candidate['lon'], 'coverage_assessment.candidate.lon', -180, 180
    )
    candidate_profile = _validate_assessment_radio_profile(
        candidate.get('radio_profile'),
        'coverage_assessment.candidate.radio_profile',
    )
    settings = document['settings']
    if not isinstance(settings, dict) or 'proposed_repeater' in settings:
        raise ValueError(
            'coverage_assessment.settings must be an object without proposed_repeater'
        )
    assessment_document = dict(settings)
    assessment_document['proposed_repeater'] = {
        'coordinates': [latitude, longitude],
        'antenna_height_m': plan_request['candidate_height_m'],
        'radio_profile': candidate_profile,
    }
    return {
        'candidate_coordinates': (latitude, longitude),
        'request': validate_coverage_assessment_request(assessment_document),
    }


def validate_coverage_comparison_request(document):
    if not isinstance(document, dict):
        raise ValueError('Expected JSON object')
    allowed = {
        'assessment',
        'candidates',
        'max_total_path_evaluations',
    }
    if set(document) - allowed or not {'assessment', 'candidates'} <= set(document):
        raise ValueError(
            'Coverage comparison requires assessment settings and candidates'
        )
    raw_candidates = document['candidates']
    if not isinstance(raw_candidates, list):
        raise ValueError('candidates must be an array')
    if len(raw_candidates) > MAX_COVERAGE_COMPARISON_CANDIDATES:
        raise PlanningLimitError(
            'Candidate comparison is limited to '
            f'{MAX_COVERAGE_COMPARISON_CANDIDATES} sites'
        )
    if len(raw_candidates) < 2:
        raise ValueError('At least two candidate sites are required for comparison')

    candidates = []
    seen_ids = set()
    seen_coordinates = set()
    for index, candidate in enumerate(raw_candidates):
        name = f'candidates[{index}]'
        if not isinstance(candidate, dict) or set(candidate) - {
            'candidate_id',
            'coordinates',
            'antenna_height_m',
            'radio_profile',
        }:
            raise ValueError(
                f'{name} must contain candidate_id, coordinates, antenna_height_m, and optional radio_profile'
            )
        candidate_id = candidate.get('candidate_id')
        if (
            not isinstance(candidate_id, str)
            or not candidate_id
            or len(candidate_id) > 64
        ):
            raise ValueError(f'{name}.candidate_id must be 1 to 64 characters')
        if candidate_id in seen_ids:
            raise ValueError('candidate_id values must be unique')
        seen_ids.add(candidate_id)
        coordinates = candidate.get('coordinates')
        if not isinstance(coordinates, (list, tuple)) or len(coordinates) != 2:
            raise ValueError(f'{name}.coordinates must be a latitude/longitude pair')
        latitude = _assessment_number(
            coordinates[0], f'{name}.coordinates[0]', -90, 90
        )
        longitude = _assessment_number(
            coordinates[1], f'{name}.coordinates[1]', -180, 180
        )
        coordinate_key = (latitude, longitude)
        if coordinate_key in seen_coordinates:
            raise ValueError('candidate sites must have distinct coordinates')
        seen_coordinates.add(coordinate_key)
        candidates.append({
            'candidate_id': candidate_id,
            'coordinates': coordinate_key,
            'antenna_height_m': _assessment_number(
                candidate.get('antenna_height_m'),
                f'{name}.antenna_height_m',
                0,
                1000,
            ),
            'radio_profile': _validate_assessment_radio_profile(
                candidate.get('radio_profile'),
                f'{name}.radio_profile',
            ),
        })

    settings = document['assessment']
    if not isinstance(settings, dict) or 'proposed_repeater' in settings:
        raise ValueError(
            'assessment must be an object without proposed_repeater'
        )
    candidates.sort(key=lambda candidate: candidate['candidate_id'])
    first_candidate = candidates[0]
    assessment_document = dict(settings)
    assessment_document['proposed_repeater'] = {
        'coordinates': first_candidate['coordinates'],
        'antenna_height_m': first_candidate['antenna_height_m'],
        'radio_profile': first_candidate['radio_profile'],
    }
    assessment_request = validate_coverage_assessment_request(
        assessment_document
    )
    max_total_path_evaluations = document.get(
        'max_total_path_evaluations',
        MAX_COVERAGE_COMPARISON_PATH_EVALUATIONS,
    )
    if (
        isinstance(max_total_path_evaluations, bool)
        or not isinstance(max_total_path_evaluations, int)
        or not len(candidates)
        <= max_total_path_evaluations
        <= MAX_COVERAGE_COMPARISON_PATH_EVALUATIONS
    ):
        raise PlanningLimitError(
            'max_total_path_evaluations must be between the candidate count and '
            f'{MAX_COVERAGE_COMPARISON_PATH_EVALUATIONS}'
        )
    return {
        'candidates': candidates,
        'assessment_request': assessment_request,
        'max_total_path_evaluations': max_total_path_evaluations,
        'per_candidate_path_limit': min(
            assessment_request['max_path_evaluations'],
            max_total_path_evaluations // len(candidates),
        ),
    }
