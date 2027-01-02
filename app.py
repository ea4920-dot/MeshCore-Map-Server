import os, json, sqlite3, hmac, math, time, re, unicodedata, gzip
import tempfile
from crc_engine_config import apply_rf_profile
apply_rf_profile()
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from flask import Flask, request, jsonify, render_template, Response
from werkzeug.exceptions import RequestEntityTooLarge
from active_probes import ensure_probe_schema, probe_squares, save_probes, validate_probes
from repeater_matching import load_matcher
from coverage import (
    MAX_PACKET_HEX_TEXT_SIZE,
    build_index,
    classify,
    diagnose_route,
    normalize_directory,
)
from coverage_grid import generate_coverage_grid
from stage_c3_current_evidence import load_bounded_observations
from stage_d3_spatial_evidence import assess_spatial_coverage
from stage_d2_locations import (ensure_schema as ensure_d2_location_schema,
    validate_confirmation as validate_d2_confirmation, validate_key as validate_d2_key,
    list_confirmations as list_d2_confirmations, save_confirmation as save_d2_confirmation,
    withdraw_confirmation as withdraw_d2_confirmation)
from repeater_sync import LIVE_SOURCE_URL, SOURCE_URL, ensure_sync_tables, latest_revision, repeaters_since, working_repeaters
from location_lab import (
    MAX_ESTIMATE_OBSERVATIONS,
    MAX_OBSERVATION_SCAN,
    MAX_GRID_SIZE,
    MIN_GRID_SIZE,
    EstimationTimeout,
    InsufficientEvidence,
    attribute_receptions,
    diagnose_observations,
    distance_km,
    estimate_location,
    _open_dem,
)
from repeater_planner import (
    MAX_CONNECTIVITY_DIAGNOSTIC_OBSERVATIONS,
    MAX_PLANNING_ROWS,
    PlanningLimitError,
    assess_candidate_connections,
    plan_repeater_sites,
    validate_connection_request,
    validate_plan_request,
)
from coverage_analysis import (
    MAX_DIAGNOSTIC_OBSERVATIONS,
    MAX_CELL_SIZE_M,
    MIN_CELL_SIZE_M,
    analyze_coverage,
    prepare_repeater_index,
)
from coverage_assessment import (
    MAX_ASSESSMENT_CELLS,
    MAX_PATH_EVALUATIONS,
    MAX_EXISTING_REPEATERS,
    assess_geographical_coverage,
)
from coverage_screening import (
    MAX_COVERAGE_TERRAIN_WORK_UNITS,
    create_terrain_work_budget,
)

MAX_V2_DIRECTORY = 10000
DEFAULT_V2_SCAN = 1000
MAX_V2_SCAN = 5000
MAX_V2_SESSION_LENGTH = 256
MAX_DECODER_DIAGNOSTIC_LIMIT = 100
MAX_ASSESSMENT_DIRECTORY_SCAN = 10_000
MAX_COVERAGE_COMPARISON_CANDIDATES = 5
MAX_COVERAGE_COMPARISON_PATH_EVALUATIONS = MAX_PATH_EVALUATIONS
COVERAGE_ASSESSMENT_TIME_LIMIT_SECONDS = 10.0
# Deployment-level tuning, never client-controlled. The default remains 100,000.
# Reject invalid configurations at startup rather than silently disabling limits.
def _configured_coverage_terrain_budget():
    raw = os.getenv('COVERAGE_TERRAIN_WORK_UNITS', '100000')
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError('COVERAGE_TERRAIN_WORK_UNITS must be an integer') from error
    if not 1 <= value <= MAX_COVERAGE_TERRAIN_WORK_UNITS:
        raise ValueError(
            'COVERAGE_TERRAIN_WORK_UNITS must be between 1 and '
            f'{MAX_COVERAGE_TERRAIN_WORK_UNITS}'
        )
    return value


COVERAGE_TERRAIN_WORK_UNITS = _configured_coverage_terrain_budget()
ASSESSMENT_RADIO_FIELDS = frozenset({
    'transmit_power_dbm',
    'transmit_antenna_gain_dbi',
    'receive_antenna_gain_dbi',
    'transmit_system_loss_db',
    'receive_system_loss_db',
    'receiver_sensitivity_dbm',
})

DATA = Path(os.getenv('DATA_DIR', '/data'))
DATA.mkdir(parents=True, exist_ok=True)
DB = DATA / 'wardriver.sqlite'
TOKEN = os.getenv('UPLOAD_TOKEN', '')
ORIGIN = os.getenv('ALLOWED_ORIGIN', 'https://ea4920-dot.github.io')
app = Flask(__name__)
# Set when the image is built (Dockerfile). It is on the page, and makes browsers fetch changed files.
app.jinja_env.globals['app_version'] = os.getenv('APP_VERSION') or 'dev'
from crc_engine_config import configure_app as configure_crc_engine
configure_crc_engine(app)
app.config['MAX_CONTENT_LENGTH'] = int(os.getenv('MAX_UPLOAD_BYTES', '10485760'))
MAX_DEM_UPLOAD_BYTES = int(os.getenv('MAX_DEM_UPLOAD_BYTES', str(250 * 1024 * 1024)))
DEM_FILENAME = 'uploaded-terrain.tif'

def connect():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA journal_mode=WAL')
    return c


def connect_readonly():
    uri = DB.resolve().as_uri() + '?mode=ro'
    connection = sqlite3.connect(uri, uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA query_only=ON')
    return connection

def init():
    with connect() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,created_at TEXT NOT NULL,source TEXT,packets INTEGER,track INTEGER);
        CREATE TABLE IF NOT EXISTS observations(id INTEGER PRIMARY KEY AUTOINCREMENT,session_id TEXT NOT NULL,kind TEXT NOT NULL,ts TEXT,lat REAL,lon REAL,rssi REAL,snr REAL,accuracy REAL,payload_hex TEXT,node_id TEXT,FOREIGN KEY(session_id) REFERENCES sessions(id));
        CREATE INDEX IF NOT EXISTS obs_session ON observations(session_id);
        CREATE INDEX IF NOT EXISTS obs_kind ON observations(kind);
        CREATE TABLE IF NOT EXISTS repeaters(public_key TEXT PRIMARY KEY,name TEXT NOT NULL,lat REAL,lon REAL);
        ''')
        ensure_sync_tables(c)
        # D1: additive, idempotent migration. Existing session IDs and observations
        # remain unchanged. Legacy rows retain NULL survey metadata.
        existing = {row['name'] for row in c.execute('PRAGMA table_info(sessions)')}
        for column, definition in (
            ('survey_id', 'TEXT'),
            ('segment_index', 'INTEGER'),
            ('antenna_gain_dbi', 'REAL'),
        ):
            if column not in existing:
                c.execute(f'ALTER TABLE sessions ADD COLUMN {column} {definition}')
        ensure_d2_location_schema(c)
        ensure_probe_schema(c)
        # Older imports stored "no position" as 0,0, which looked like a real place.
        c.execute('UPDATE repeaters SET lat=NULL, lon=NULL WHERE lat=0 AND lon=0')
        c.execute('''CREATE UNIQUE INDEX IF NOT EXISTS sessions_survey_segment
                     ON sessions(survey_id, segment_index)
                     WHERE survey_id IS NOT NULL AND segment_index IS NOT NULL''')
init()

@app.after_request
def cors(resp):
    if request.headers.get('Origin') == ORIGIN:
        resp.headers['Access-Control-Allow-Origin'] = ORIGIN
        resp.vary.add('Origin')
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization'
        resp.headers['Access-Control-Allow-Methods'] = 'POST, OPTIONS, GET'
    return resp

# Map data is large, repetitive JSON: compressed it is about a tenth of the size,
# which matters most on a home internet upload.
COMPRESS_FROM_BYTES = 2048


@app.after_request
def compress_json(resp):
    if resp.mimetype != 'application/json' or resp.direct_passthrough:
        return resp
    resp.vary.add('Accept-Encoding')
    if (resp.status_code != 200 or 'Content-Encoding' in resp.headers
            or request.accept_encodings['gzip'] <= 0):
        return resp
    body = resp.get_data()
    if len(body) >= COMPRESS_FROM_BYTES:
        resp.set_data(gzip.compress(body, compresslevel=4))
        resp.headers['Content-Encoding'] = 'gzip'
    return resp

def authorized():
    supplied = request.headers.get('Authorization', '').removeprefix('Bearer ').strip()
    # Compare bytes: compare_digest raises TypeError on non-ASCII text, which
    # turned a mistyped token into HTTP 500 instead of 401.
    return bool(TOKEN) and hmac.compare_digest(
        supplied.encode('utf-8', 'surrogateescape'),
        TOKEN.encode('utf-8', 'surrogateescape'),
    )


def dem_directory():
    return Path(os.getenv('DEM_DATA_DIR') or DATA / 'dem')


def inspect_dem_file(path):
    import numpy as np
    import rasterio
    from rasterio.warp import transform_bounds

    try:
        with rasterio.open(path) as dataset:
            if dataset.driver != 'GTiff':
                raise ValueError('File is not a GeoTIFF raster')
            if dataset.crs is None:
                raise ValueError('GeoTIFF must define a coordinate reference system')
            if dataset.count != 1:
                raise ValueError('GeoTIFF must contain exactly one elevation band')
            if dataset.width < 2 or dataset.height < 2:
                raise ValueError('Elevation raster dimensions must be at least 2 by 2 pixels')
            if dataset.width > 100_000 or dataset.height > 100_000:
                raise ValueError('Elevation raster dimensions exceed the supported maximum')
            if dataset.width * dataset.height > 250_000_000:
                raise ValueError('Elevation raster contains too many pixels')
            if dataset.dtypes[0] not in {
                'uint8', 'int8', 'uint16', 'int16', 'uint32', 'int32',
                'uint64', 'int64', 'float32', 'float64',
            }:
                raise ValueError('Elevation band must use a supported numeric data type')
            resolution = tuple(abs(float(value)) for value in dataset.res)
            if any(not math.isfinite(value) or value <= 0 for value in resolution):
                raise ValueError('GeoTIFF must have a valid non-zero pixel resolution')
            bounds = transform_bounds(dataset.crs, 'EPSG:4326', *dataset.bounds, densify_pts=21)
            if not all(math.isfinite(value) for value in bounds):
                raise ValueError('GeoTIFF geographic bounds are not finite')
            if not (-180 <= bounds[0] <= 180 and -90 <= bounds[1] <= 90
                    and -180 <= bounds[2] <= 180 and -90 <= bounds[3] <= 90
                    and bounds[0] < bounds[2] and bounds[1] < bounds[3]):
                raise ValueError('GeoTIFF geographic bounds are invalid')

            samples = []
            for row in (0, dataset.height // 2, dataset.height - 1):
                for col in (0, dataset.width // 2, dataset.width - 1):
                    try:
                        value = next(dataset.sample([dataset.xy(row, col)]))[0]
                    except (IndexError, ValueError, TypeError, StopIteration):
                        continue
                    if dataset.nodata is not None and value == dataset.nodata:
                        continue
                    if np.isfinite(value):
                        samples.append(float(value))
            if not samples:
                raise ValueError('GeoTIFF contains no readable, non-nodata elevation samples')
            return {
                'crs': dataset.crs.to_string(),
                'resolution': [resolution[0], resolution[1]],
                'bounds': {
                    'west': bounds[0],
                    'south': bounds[1],
                    'east': bounds[2],
                    'north': bounds[3],
                },
                'width': dataset.width,
                'height': dataset.height,
            }
    except (OSError, rasterio.errors.RasterioError) as error:
        raise ValueError('File is not a readable GeoTIFF raster') from error


def number(value, minimum=None, maximum=None):
    if value is None: return None
    v = float(value)
    if not math.isfinite(v) or (minimum is not None and v < minimum) or (maximum is not None and v > maximum):
        raise ValueError('Invalid measurement')
    return v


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


class CoverageAssessmentDirectoryError(ValueError):
    """A selected assessment repeater is absent or unusable in the directory."""


def run_coverage_assessment(
    assessment_request,
    directory_rows=None,
    *,
    datasets=None,
    terrain_status=None,
    terrain_warning=None,
    budget=None,
    deadline=None,
    existing_state_cache=None,
    manual_backhaul=None,
    manual_origin=None,
):
    existing_repeaters = []
    active_ids = assessment_request['active_repeater_ids']
    if active_ids:
        if directory_rows is None:
            with closing(connect_readonly()) as connection:
                directory_rows = connection.execute(
                    '''SELECT public_key,name,lat,lon
                       FROM repeaters
                       ORDER BY public_key
                       LIMIT ?''',
                    (MAX_ASSESSMENT_DIRECTORY_SCAN + 1,),
                ).fetchall()
        if len(directory_rows) > MAX_ASSESSMENT_DIRECTORY_SCAN:
            raise PlanningLimitError(
                'Repeater directory scan is limited to '
                f'{MAX_ASSESSMENT_DIRECTORY_SCAN} entries'
            )
        directory_by_key = {
            row['public_key']: row
            for row in directory_rows
        }
        missing_ids = sorted(set(active_ids) - set(directory_by_key))
        if missing_ids:
            raise CoverageAssessmentDirectoryError(
                'Every selected active repeater must exist in the imported directory'
            )
        for repeater_id in active_ids:
            row = directory_by_key[repeater_id]
            try:
                latitude, longitude = float(row['lat']), float(row['lon'])
            except (OverflowError, TypeError, ValueError):
                raise CoverageAssessmentDirectoryError(
                    'Every selected active repeater must have valid directory coordinates'
                ) from None
            if not (
                math.isfinite(latitude)
                and math.isfinite(longitude)
                and -90 <= latitude <= 90
                and -180 <= longitude <= 180
            ):
                raise CoverageAssessmentDirectoryError(
                    'Every selected active repeater must have valid directory coordinates'
                )
            existing_repeaters.append({
                'repeater_id': repeater_id,
                'coordinates': (latitude, longitude),
                'antenna_height_m': assessment_request[
                    'existing_antenna_height_m'
                ],
                'radio_profile': assessment_request[
                    'existing_radio_profiles'
                ].get(repeater_id),
            })

    owns_datasets = datasets is None
    if owns_datasets:
        datasets, terrain_status, terrain_warning = _open_dem(dem_directory())
    if budget is None:
        budget = create_terrain_work_budget(
            maximum=COVERAGE_TERRAIN_WORK_UNITS
        )
    if deadline is None:
        deadline = time.monotonic() + COVERAGE_ASSESSMENT_TIME_LIMIT_SECONDS
    try:
        result = assess_geographical_coverage(
            boundary=assessment_request['boundary'],
            cell_size_m=assessment_request['cell_size_m'],
            existing_repeaters=existing_repeaters,
            active_repeater_ids=active_ids,
            proposed_repeater=assessment_request['proposed_repeater'],
            receiver_radio_profile=assessment_request[
                'receiver_radio_profile'
            ],
            receiver_antenna_height_m=assessment_request[
                'receiver_antenna_height_m'
            ],
            radio_frequency_mhz=assessment_request['radio_frequency_mhz'],
            fresnel_clearance_fraction=assessment_request[
                'fresnel_clearance_fraction'
            ],
            required_link_margin_db=assessment_request[
                'required_link_margin_db'
            ],
            direction=assessment_request['direction'],
            dem_resolution_m=assessment_request['dem_resolution_m'],
            datasets=datasets,
            budget=budget,
            deadline=deadline,
            max_cells=assessment_request['max_cells'],
            max_path_evaluations=assessment_request[
                'max_path_evaluations'
            ],
            existing_state_cache=existing_state_cache,
            manual_backhaul=manual_backhaul, manual_origin=manual_origin,
        )
    finally:
        if owns_datasets:
            for dataset in datasets:
                dataset.close()
    result['terrain_data'] = {
        'status': terrain_status,
        'warning': terrain_warning,
    }
    return result

@app.get('/health')
def health(): return jsonify(status='ok')


@app.post('/api/terrain/upload')
def upload_terrain():
    if not TOKEN:
        return jsonify(error='Server upload token not configured'), 503
    if not authorized():
        return jsonify(error='Unauthorized'), 401
    managed = os.environ.get('RF_CRC_AUTO_PREPARE') == '1'
    if request.mimetype != 'application/octet-stream':
        return jsonify(error='Content-Type must be application/octet-stream'), 415
    if MAX_DEM_UPLOAD_BYTES <= 0:
        return jsonify(error='DEM uploads are disabled by server configuration'), 503

    request.max_content_length = MAX_DEM_UPLOAD_BYTES
    directory = DATA / "terrain-pending" if managed else dem_directory()
    temporary_path = None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode='wb',
            prefix='.terrain-upload-',
            suffix='.tmp',
            dir=directory,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            size = 0
            while True:
                chunk = request.stream.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_DEM_UPLOAD_BYTES:
                    raise RequestEntityTooLarge()
                temporary.write(chunk)
            temporary.flush()
            os.fsync(temporary.fileno())

        if size == 0:
            return jsonify(error='DEM upload is empty'), 400
        metadata = inspect_dem_file(temporary_path)
        destination = directory / DEM_FILENAME
        if managed:
            import rasterio
            with rasterio.open(temporary_path) as dataset:
                if dataset.nodata is None:
                    raise ValueError("Managed DEM requires NoData metadata")
        os.replace(temporary_path, destination)
        temporary_path = None
        metadata.update(filename=DEM_FILENAME, size_bytes=size)
        if managed:
            metadata.update(restart_required=True, activation="pending")
            return jsonify(metadata), 202
        return jsonify(metadata), 201
    except RequestEntityTooLarge:
        return jsonify(
            error='DEM upload exceeds the configured size limit',
            maximum_bytes=MAX_DEM_UPLOAD_BYTES,
        ), 413
    except ValueError as error:
        return jsonify(error='Invalid DEM GeoTIFF', detail=str(error)), 400
    except OSError:
        return jsonify(error='Unable to store DEM upload'), 500
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                app.logger.exception('Failed to remove temporary DEM upload file')


@app.before_request
def block_unconfigured_rf():
    if os.environ.get('RF_CRC_BOOTSTRAP') == '1' and (
        request.path.startswith('/api/lab/') or request.path.startswith('/api/d3/')
    ):
        return jsonify(error='Upload terrain and restart the server before RF assessment'), 503


@app.get('/api/terrain/activation')
def terrain_activation():
    return jsonify(managed=os.environ.get('RF_CRC_AUTO_PREPARE') == '1',
                   pending=(DATA / 'terrain-pending' / DEM_FILENAME).is_file(),
                   bootstrap=os.environ.get('RF_CRC_BOOTSTRAP') == '1')


@app.get('/api/terrain/status')
def terrain_status():
    directory = dem_directory()
    try:
        files = sorted(
            path for path in directory.iterdir()
            if path.is_file() and path.suffix.lower() in ('.tif', '.tiff')
        )
    except OSError:
        files = []
    first, extents = None, []
    for path in files[:16]:
        try:
            metadata = inspect_dem_file(path)
            size = path.stat().st_size
        except (OSError, ValueError):
            continue
        extents.append(metadata['bounds'])
        first = first or dict(
            available=True,
            filename=path.name,
            size_bytes=size,
            crs=metadata['crs'],
            resolution=metadata['resolution'],
            bounds=metadata['bounds'],
        )
    if first:
        # The maps are limited to this: the box around every terrain file, not only the first.
        area = {side: pick(extent[side] for extent in extents)
                for side, pick in (('west', min), ('south', min), ('east', max), ('north', max))}
        return jsonify(**first, area=area)
    return jsonify(available=False, filename=None)


def validate_survey_metadata(obj, sid):
    """Optional D1 upload extension; legacy payloads remain valid unchanged.

    A survey is one Start Recording action, possibly split across uploads.
    The survey_id equals the first segment's existing session ID. The nominal
    antenna gain is self-reported equipment metadata, not measured RF evidence.
    """
    has_survey = 'survey_id' in obj
    has_index = 'segment_index' in obj
    if has_survey != has_index:
        raise ValueError('survey_id and segment_index must be supplied together')
    survey_id, segment_index = None, None
    if has_survey:
        survey_id = obj['survey_id']
        segment_index = obj['segment_index']
        # Receiver names may contain Unicode. Match the existing session-ID
        # contract, but reject control/format characters and surrounding space.
        # No regex ASCII-only restriction: IDs are always SQL parameters.
        if (not isinstance(survey_id, str) or not 1 <= len(survey_id) <= 120
                or survey_id != survey_id.strip() or not survey_id.isprintable()
                or any(unicodedata.category(ch).startswith('C') for ch in survey_id)):
            raise ValueError('Invalid survey_id')
        if type(segment_index) is not int or not 0 <= segment_index <= 100000:
            raise ValueError('Invalid segment_index')
        if segment_index == 0 and sid != survey_id:
            raise ValueError('The first segment session_id must equal survey_id')
        if segment_index > 0 and sid == survey_id:
            raise ValueError('The survey_id is reserved for segment zero')
    gain = obj.get('antenna_gain_dbi')
    if 'antenna_gain_dbi' in obj:
        if not has_survey or type(gain) not in (int, float):
            raise ValueError('Invalid antenna_gain_dbi')
        if not math.isfinite(gain) or not -20 <= gain <= 30:
            raise ValueError('Invalid antenna_gain_dbi')
        gain = float(gain)
    return survey_id, segment_index, gain


@app.route('/api/sessions', methods=['POST', 'OPTIONS'])
def upload():
    if request.method == 'OPTIONS': return Response(status=204)
    if not TOKEN: return jsonify(error='Server upload token not configured'), 503
    if not authorized(): return jsonify(error='Unauthorized'), 401
    obj = request.get_json(silent=True)
    if not isinstance(obj, dict): return jsonify(error='Expected JSON object'), 400
    sid, packets, track = obj.get('session_id'), obj.get('packets'), obj.get('track')
    if not isinstance(sid, str) or not 1 <= len(sid) <= 120 or not isinstance(packets, list) or not isinstance(track, list):
        return jsonify(error='Required: session_id string, packets array, track array'), 400
    if len(packets) + len(track) > 100000: return jsonify(error='Too many observations'), 413
    try:
        survey_id, segment_index, antenna_gain_dbi = validate_survey_metadata(obj, sid)
        probes = validate_probes(obj.get('probes'))
    except ValueError as error:
        return jsonify(error=str(error)), 400
    rows = []
    for kind, items in [('packet', packets), ('track', track)]:
        for item in items:
            if not isinstance(item, dict): return jsonify(error='Invalid observation'), 400
            try:
                lat = number(item.get('lat'), -90, 90)
                lon = number(item.get('lon'), -180, 180)
                rssi = number(item.get('rssi'))
                snr = number(item.get('snr'))
                acc = number(item.get('accuracy_m'), 0)
            except (ValueError, TypeError): return jsonify(error='Invalid coordinates or measurements'), 400
            ts = str(item.get('timestamp', ''))[:64]
            payload = str(item.get('payload_hex') or '') if kind == 'packet' else None
            if payload is not None and len(payload) > MAX_PACKET_HEX_TEXT_SIZE:
                return jsonify(error='payload_hex exceeds the supported text size'), 413
            node = str(item.get('node_id'))[:128] if item.get('node_id') else None
            rows.append((sid, kind, ts, lat, lon, rssi, snr, acc, payload, node))
    try:
        with connect() as c:
            if c.execute('SELECT id FROM sessions WHERE id=?', (sid,)).fetchone():
                return jsonify(status='already_exists', session_id=sid), 200
            # Detect conflicting segment ownership before writing observations.
            # Keep the session-ID idempotency contract unchanged.
            if survey_id is not None:
                taken = c.execute(
                    'SELECT id FROM sessions WHERE survey_id=? AND segment_index=?',
                    (survey_id, segment_index)).fetchone()
                if taken:
                    return jsonify(error='Survey segment index already belongs to another session'), 409
            c.execute('''INSERT INTO sessions
                         (id,created_at,source,packets,track,survey_id,segment_index,antenna_gain_dbi)
                         VALUES(?,?,?,?,?,?,?,?)''',
                      (sid, datetime.now(timezone.utc).isoformat(),
                       str(obj.get('source', 'WarDriver'))[:100], len(packets), len(track),
                       survey_id, segment_index, antenna_gain_dbi))
            c.executemany('INSERT INTO observations(session_id,kind,ts,lat,lon,rssi,snr,accuracy,payload_hex,node_id) VALUES(?,?,?,?,?,?,?,?,?,?)', rows)
            save_probes(c, sid, probes)
    except sqlite3.IntegrityError:
        return jsonify(error='Survey segment conflict'), 409
    return jsonify(status='saved', session_id=sid, packets=len(packets), track=len(track)), 201


@app.route('/api/sessions/metadata', methods=['POST', 'OPTIONS'])
def backfill_session_survey_metadata():
    '''Attach D1 metadata to an already-uploaded session, without packet writes.

    Intended for authenticated historical D1 uploads that were accepted by
    C3-R1 before the survey-aware server was deployed. This is not an RF
    verification endpoint. No metadata is inferred from session IDs.
    '''
    if request.method == 'OPTIONS':
        return Response(status=204)
    if not TOKEN:
        return jsonify(error='Server upload token not configured'), 503
    if not authorized():
        return jsonify(error='Unauthorized'), 401
    obj = request.get_json(silent=True)
    if not isinstance(obj, dict):
        return jsonify(error='Expected JSON object'), 400
    if set(obj) - {'session_id', 'survey_id', 'segment_index', 'antenna_gain_dbi'}:
        return jsonify(error='Unsupported metadata field'), 400
    sid = obj.get('session_id')
    if not isinstance(sid, str) or not 1 <= len(sid) <= 120:
        return jsonify(error='Invalid session_id'), 400
    if 'survey_id' not in obj or 'segment_index' not in obj:
        return jsonify(error='survey_id and segment_index are required'), 400
    try:
        survey_id, segment_index, gain = validate_survey_metadata(obj, sid)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    try:
        with connect() as c:
            row = c.execute('''SELECT survey_id, segment_index, antenna_gain_dbi
                               FROM sessions WHERE id=?''', (sid,)).fetchone()
            if row is None:
                return jsonify(error='Session not found'), 404
            taken = c.execute('''SELECT id FROM sessions
                                 WHERE survey_id=? AND segment_index=? AND id<>?''',
                              (survey_id, segment_index, sid)).fetchone()
            if taken is not None:
                return jsonify(error='Survey segment index already belongs to another session'), 409
            # Existing D1 assignments are immutable. A missing antenna gain
            # may be filled in later, but an existing value is never replaced.
            if row['survey_id'] is not None or row['segment_index'] is not None:
                if row['survey_id'] != survey_id or row['segment_index'] != segment_index:
                    return jsonify(error='Session already has different survey metadata'), 409
                existing_gain = row['antenna_gain_dbi']
                if gain is not None and existing_gain is not None and existing_gain != gain:
                    return jsonify(error='Session already has different antenna metadata'), 409
                if gain is not None and existing_gain is None:
                    c.execute('''UPDATE sessions SET antenna_gain_dbi=?
                                 WHERE id=? AND antenna_gain_dbi IS NULL''', (gain, sid))
                    return jsonify(status='metadata_updated', session_id=sid), 200
                return jsonify(status='already_exists', session_id=sid), 200
            c.execute('''UPDATE sessions
                         SET survey_id=?, segment_index=?, antenna_gain_dbi=?
                         WHERE id=? AND survey_id IS NULL AND segment_index IS NULL''',
                      (survey_id, segment_index, gain, sid))
    except sqlite3.IntegrityError:
        return jsonify(error='Survey segment conflict'), 409
    return jsonify(status='metadata_updated', session_id=sid), 200

@app.get('/api/sessions')
def sessions():
    with connect() as c:
        rows = c.execute('SELECT * FROM sessions ORDER BY created_at DESC LIMIT 500').fetchall()
    return jsonify([dict(row) for row in rows])

@app.get('/api/observations')
def observations():
    # Raw rows include timestamped driving tracks, so they are not public.
    if not TOKEN: return jsonify(error='Server upload token not configured'), 503
    if not authorized(): return jsonify(error='Unauthorized'), 401
    sid = request.args.get('session', '')
    with connect() as c:
        if sid:
            rows = c.execute('SELECT kind,ts,lat,lon,rssi,snr,accuracy,node_id FROM observations WHERE session_id=? AND lat IS NOT NULL AND lon IS NOT NULL ORDER BY id LIMIT 25000', (sid,)).fetchall()
        else:
            rows = c.execute('SELECT kind,ts,lat,lon,rssi,snr,accuracy,node_id FROM observations WHERE lat IS NOT NULL AND lon IS NOT NULL ORDER BY id DESC LIMIT 25000').fetchall()
    return jsonify([dict(row) for row in rows])

@app.route('/api/repeaters/import', methods=['POST', 'OPTIONS'])
def import_repeaters():
    if request.method == 'OPTIONS': return Response(status=204)
    if not TOKEN: return jsonify(error='Server upload token not configured'), 503
    if not authorized(): return jsonify(error='Unauthorized'), 401
    obj = request.get_json(silent=True)
    try: repeaters = normalize_directory(obj)
    except (ValueError, TypeError): return jsonify(error='Invalid repeater directory'), 400
    if not repeaters: return jsonify(error='No valid type-2 repeaters'), 400
    with connect() as c:
        c.execute('DELETE FROM repeaters')
        c.executemany('INSERT INTO repeaters(public_key,name,lat,lon) VALUES(:public_key,:name,:lat,:lon)', repeaters)
    return jsonify(status='saved', repeaters=len(repeaters))


# D2-dev.2: on-demand authenticated evidence and manual location confirmation.
# No public coordinates, no RF commands, and no change to directory coordinates.
@app.route('/api/d2/location-candidates', methods=['POST', 'OPTIONS'])
def d2_location_candidates():
    if request.method == 'OPTIONS': return Response(status=204)
    if not TOKEN: return jsonify(error='Server upload token not configured'), 503
    if not authorized(): return jsonify(error='Unauthorized'), 401
    from stage_d2_repeater_evidence import assess_repeater_evidence
    with connect_readonly() as c:
        try:
            report = assess_repeater_evidence(c)
        except ValueError as error:
            return jsonify(error=str(error)), 409
        confirmed = list_d2_confirmations(c)
        directory = {row['public_key']: dict(row) for row in c.execute(
            'SELECT public_key,name,lat,lon FROM repeaters')}
    evidence = {r['public_key']: r for r in report['repeaters']}
    result = []
    for key in sorted(set(evidence) | set(confirmed)):
        if key not in directory:
            continue
        row = directory[key]
        item = evidence.get(key, {})
        result.append({
            'public_key': key, 'name': row['name'],
            'published_lat': row['lat'], 'published_lon': row['lon'],
            'likely_packet_count': item.get('likely_packet_count', 0),
            'independent_d1_survey_count': item.get('independent_d1_survey_count', 0),
            'eligible_for_location_confirmation': item.get('eligible_for_location_confirmation', False),
            'eligibility_state': item.get('eligibility_state',
                                          'undetermined_partial_scan' if report['status']=='partial'
                                          else 'insufficient_independent_surveys'),
            'confirmed_location': confirmed.get(key),
        })
    return jsonify(status=report['status'], summary=report['summary'],
                   scan=report['scan'], repeaters=result,
                   caveat='Likely last-hop evidence is not direct reception or verified connectivity.'), 200


@app.route('/api/d2/locations/confirm', methods=['POST', 'OPTIONS'])
def d2_confirm_location():
    if request.method == 'OPTIONS': return Response(status=204)
    if not TOKEN: return jsonify(error='Server upload token not configured'), 503
    if not authorized(): return jsonify(error='Unauthorized'), 401
    try:
        location = validate_d2_confirmation(request.get_json(silent=True))
    except ValueError as error:
        return jsonify(error=str(error)), 400
    from stage_d2_repeater_evidence import assess_repeater_evidence
    with connect_readonly() as c:
        try:
            report = assess_repeater_evidence(c)
        except ValueError as error:
            return jsonify(error=str(error)), 409
    eligible = {r['public_key'] for r in report['repeaters']
                if r['eligible_for_location_confirmation']}
    if location['public_key'] not in eligible:
        return jsonify(error='Not eligible: two separate recent drives with unique likely last-hop evidence required'), 409
    with connect() as c:
        exists = c.execute('SELECT 1 FROM repeaters WHERE public_key=?',
                           (location['public_key'],)).fetchone()
        if not exists:
            return jsonify(error='Repeater no longer in directory'), 404
        save_d2_confirmation(c, location)
    return jsonify(status='location_confirmed', public_key=location['public_key'],
                   caveat='User-confirmed location; radio connectivity remains unverified'), 200


@app.route('/api/d2/locations/withdraw', methods=['POST', 'OPTIONS'])
def d2_withdraw_location():
    if request.method == 'OPTIONS': return Response(status=204)
    if not TOKEN: return jsonify(error='Server upload token not configured'), 503
    if not authorized(): return jsonify(error='Unauthorized'), 401
    obj = request.get_json(silent=True)
    try:
        if not isinstance(obj, dict) or set(obj) != {'public_key'}:
            raise ValueError('Expected public_key')
        key = validate_d2_key(obj['public_key'])
    except ValueError as error:
        return jsonify(error=str(error)), 400
    with connect() as c:
        removed = withdraw_d2_confirmation(c, key)
    if not removed: return jsonify(error='No confirmed location for this repeater'), 404
    return jsonify(status='location_withdrawn', public_key=key), 200


@app.get('/api/repeaters/directory')
def repeater_directory():
    """Read-only directory for WarDriver clients.

    With ?since=<cursor from the last answer> only repeaters added or changed after
    it are sent, so a phone can ask every minute without using much data.
    """
    raw = request.args.get('since', '')
    since = int(raw) if raw.isascii() and raw.isdecimal() and len(raw) <= 15 else None
    with connect() as c:
        # Read before the rows: a change in between is then sent twice, never missed.
        cursor = latest_revision(c)
        # A cursor from the future means the database was replaced, so start again.
        partial = since is not None and since <= cursor
        rows = c.execute(
            'SELECT r.public_key, r.name, r.lat, r.lon FROM repeaters r '
            + ('JOIN repeater_changes USING (public_key) WHERE revision > ? ' if partial else '')
            + 'ORDER BY r.name, r.public_key',
            (since,) if partial else (),
        ).fetchall()

    return jsonify({
        "repeaters": [
            {
                "public_key": row["public_key"],
                "name": row["name"],
                "type": 2,
                "latitude": row["lat"],
                "longitude": row["lon"],
            }
            for row in rows
        ],
        "count": len(rows),
        "cursor": cursor,
        "partial": partial,
    })


@app.get('/api/repeaters/sync-status')
def repeater_sync_status():
    """Return the most recent successful directory refreshes."""
    with connect() as c:
        metadata = dict(c.execute(
            "SELECT key, value FROM repeater_sync_meta"
        ).fetchall())
        total = c.execute("SELECT COUNT(*) FROM repeaters").fetchone()[0]
        cursor = latest_revision(c)

    return jsonify({
        "source": SOURCE_URL,
        "last_success": metadata.get("last_success"),
        "last_count": int(metadata.get("last_count", 0)),
        "live_source": LIVE_SOURCE_URL or None,
        "live_last_success": metadata.get("live_last_success"),
        "live_last_count": int(metadata.get("live_last_count", 0)),
        "stored_repeaters": total,
        "cursor": cursor,
    })


# Map-only evidence view. Do not change C3/D1 planning inputs or delete legacy data.
# D1-tagged here means an uploaded survey identity with a GPS-qualified packet;
# it is NOT a claim of D1 planner eligibility or independent survey support.
_COVERAGE_D1_SQL = ("s.survey_id IS NOT NULL AND length(trim(s.survey_id)) > 0 "
                    "AND s.segment_index IS NOT NULL AND s.segment_index >= 0 "
                    "AND o.accuracy > 0 AND o.accuracy <= 100000 "
                    "AND julianday(o.ts) IS NOT NULL")


def _coverage_map_parameters():
    # Legacy clients without parameters retain the original lifetime/all scope.
    allowed = {'session', 'limit', 'period', 'd1_only'}
    if set(request.args) - allowed:
        raise ValueError('Unsupported coverage map filter')
    if any(len(request.args.getlist(key)) > 1 for key in allowed):
        raise ValueError('Duplicate coverage map filter')
    period = request.args.get('period', 'all')
    if period not in ('7', '30', 'all'):
        raise ValueError('period must be 7, 30 or all')
    d1_only = request.args.get('d1_only', '0')
    if d1_only not in ('0', '1'):
        raise ValueError('d1_only must be 0 or 1')
    raw_limit = request.args.get('limit', '50000')
    if not raw_limit.isascii() or not raw_limit.isdecimal() or len(raw_limit) > 6:
        raise ValueError('Invalid coverage limit')
    limit = int(raw_limit)
    if not 1 <= limit <= 100000:
        raise ValueError('Coverage limit must be between 1 and 100000')
    sid = request.args.get('session', '')
    if len(sid) > 256 or any(ord(c) < 32 for c in sid):
        raise ValueError('Invalid session filter')
    return sid, limit, period, d1_only == '1'


@app.get('/api/probes')
def active_probe_squares():
    try:
        sid, _, period, _ = _coverage_map_parameters()
    except ValueError as error:
        return jsonify(error='Invalid coverage map filter', detail=str(error)), 400
    # The same drive and dates as the reception dots
    where, params = ['1'], []
    if sid:
        where.append('session_id=?')
        params.append(sid)
    if period != 'all':
        now = datetime.now(timezone.utc).isoformat()
        where.append('julianday(ts) >= julianday(?, ?) AND julianday(ts) <= julianday(?, ?)')
        params.extend([now, '-' + period + ' days', now, '+1 day'])
    with connect_readonly() as c:
        directory = [dict(r) for r in c.execute('SELECT public_key,name FROM repeaters')]
        return jsonify(squares=probe_squares(c, directory, ' AND '.join(where), params))


@app.get('/api/coverage')
def coverage():
    try:
        sid, limit, period, d1_only = _coverage_map_parameters()
    except ValueError as error:
        return jsonify(error='Invalid coverage map filter', detail=str(error)), 400
    # SQLite julianday handles ISO timestamps with timezone offsets. Evaluate
    # the cutoff server-side; never use a browser clock to decide eligibility.
    base = ("o.kind='packet' AND o.lat BETWEEN -90 AND 90 "
            "AND o.lon BETWEEN -180 AND 180 AND o.rssi IS NOT NULL")
    params = []
    if sid:
        base += ' AND o.session_id=?'
        params.append(sid)
    if period != 'all':
        base += ' AND julianday(o.ts) >= julianday(?, ?)'
        params.extend([datetime.now(timezone.utc).isoformat(), '-' + period + ' days'])
        base += ' AND julianday(o.ts) <= julianday(?, ?)'
        params.extend([datetime.now(timezone.utc).isoformat(), '+1 day'])
    source = 'observations o LEFT JOIN sessions s ON s.id=o.session_id'
    with connect_readonly() as c:
        directory = [dict(r) for r in c.execute('SELECT * FROM repeaters')]
        matcher = load_matcher(c, directory)
        summary = c.execute(
            'SELECT COUNT(*) AS total, COALESCE(SUM(CASE WHEN ' + _COVERAGE_D1_SQL +
            ' THEN 1 ELSE 0 END),0) AS d1 FROM ' + source + ' WHERE ' + base,
            params,
        ).fetchone()
        total = summary['total']
        d1_total = summary['d1']
        where = base + (' AND ' + _COVERAGE_D1_SQL if d1_only else '')
        rows = c.execute(
            'SELECT o.id,o.session_id,o.ts,o.lat,o.lon,o.rssi,o.snr,o.accuracy,'
            'o.payload_hex,(' + _COVERAGE_D1_SQL + ') AS d1_tagged '
            'FROM ' + source + ' WHERE ' + where + ' ORDER BY o.id DESC LIMIT ?',
            (*params, limit),
        ).fetchall()
    points = []
    counts = {}
    identification = {'by_id': 0, 'by_location': 0, 'possible': 0, 'ambiguous': 0, 'unknown': 0}
    for row in rows:
        evidence = matcher.classify(row['payload_hex'], row['lat'], row['lon'])
        key = evidence['repeater_key']
        identification['by_' + evidence['match_method'] if key else evidence['evidence']] += 1
        if key:
            counts[key] = counts.get(key, 0) + 1
        points.append({
            'lat':row['lat'],'lon':row['lon'],'rssi':row['rssi'],
            'snr':row['snr'],'ts':row['ts'],'session':row['session_id'],
            'evidence':evidence['evidence'],'repeater_key':key,
            'hash_width':evidence['width'],'match_method':evidence['match_method'],
            'd1_tagged':bool(row['d1_tagged']),
        })
    heard = [{**r, 'likely_count': counts[r['public_key']]}
             for r in directory if counts.get(r['public_key'])]
    heard.sort(key=lambda r:(r['name'].casefold(),r['public_key']))
    selected_total = d1_total if d1_only else total
    return jsonify(
        points=points, heard_repeaters=heard, total_receptions=selected_total,
        shown=len(points), capped=selected_total>limit,
        directory_count=len(directory),
        # by_id alone is what matching without position would identify.
        identification=identification,
        evidence_filter={
            'period':period, 'd1_only':d1_only,
            'd1_tagged_gps_receptions':d1_total,
            'other_receptions':total-d1_total,
            'total_in_period':total,
            'returned':len(points), 'limited':selected_total>limit,
            'definition':'D1 survey metadata + valid GPS accuracy; not necessarily planner-ranking evidence',
            'planner_inputs_unchanged':True,
        },
    )


def _coverage_v2_parameters():
    allowed = {
        'session', 'repeater_key', 'limit', 'after_id',
        'cell_size_m', 'required_snr_db', 'diagnostic',
    }
    unknown = set(request.args) - allowed
    if unknown:
        raise ValueError(f"Unknown query parameter: {sorted(unknown)[0]}")

    values = {}
    for name in allowed:
        items = request.args.getlist(name)
        if len(items) > 1:
            raise ValueError(f"{name} must be provided at most once")
        values[name] = items[0] if items else None

    session = values['session']
    if session is not None and (
        not session
        or len(session) > MAX_V2_SESSION_LENGTH
        or any(ord(char) < 32 for char in session)
    ):
        raise ValueError(
            f"session must contain 1 to {MAX_V2_SESSION_LENGTH} printable characters"
        )

    repeater_key = values['repeater_key']
    if repeater_key is not None and (
        len(repeater_key) != 64
        or any(char not in '0123456789abcdef' for char in repeater_key)
    ):
        raise ValueError("repeater_key must be a 64-character lowercase public key")

    def integer_parameter(name, default, minimum, maximum):
        raw = values[name]
        if raw is None:
            return default
        if len(raw) > 32 or not raw.isascii() or not raw.isdecimal():
            raise ValueError(f"{name} must be an integer")
        parsed = int(raw)
        if not minimum <= parsed <= maximum:
            raise ValueError(f"{name} must be between {minimum} and {maximum}")
        return parsed

    def number_parameter(name):
        raw = values[name]
        if raw is None:
            return None
        if len(raw) > 64:
            raise ValueError(f"{name} must be a finite number")
        try:
            parsed = float(raw)
        except ValueError as error:
            raise ValueError(f"{name} must be a finite number") from error
        if not math.isfinite(parsed):
            raise ValueError(f"{name} must be a finite number")
        return parsed

    cell_size = number_parameter('cell_size_m')
    if cell_size is not None and not MIN_CELL_SIZE_M <= cell_size <= MAX_CELL_SIZE_M:
        raise ValueError(
            f"cell_size_m must be between {MIN_CELL_SIZE_M:g} and "
            f"{MAX_CELL_SIZE_M:g} metres"
        )
    diagnostic = values['diagnostic']
    if diagnostic not in (None, '0', '1'):
        raise ValueError("diagnostic must be 0 or 1")
    include_candidates = diagnostic == '1'
    limit = integer_parameter('limit', DEFAULT_V2_SCAN, 1, MAX_V2_SCAN)
    if include_candidates and limit > MAX_DIAGNOSTIC_OBSERVATIONS:
        raise ValueError(
            f"diagnostic mode requires limit <= {MAX_DIAGNOSTIC_OBSERVATIONS}"
        )
    return {
        'session': session,
        'repeater_key': repeater_key,
        'limit': limit,
        'after_id': integer_parameter('after_id', 0, 0, 9_223_372_036_854_775_807),
        'cell_size_m': cell_size if cell_size is not None else 100.0,
        'required_snr_db': number_parameter('required_snr_db'),
        'include_candidates': include_candidates,
    }


@app.get('/api/coverage/v2')
def coverage_v2():
    try:
        parameters = _coverage_v2_parameters()
    except ValueError as error:
        return jsonify(error='Invalid coverage analysis query', detail=str(error)), 400

    with connect_readonly() as connection:
        directory_rows = connection.execute(
            '''SELECT public_key,name,lat,lon
               FROM repeaters
               ORDER BY public_key
               LIMIT ?''',
            (MAX_V2_DIRECTORY + 1,),
        ).fetchall()
        if len(directory_rows) > MAX_V2_DIRECTORY:
            return jsonify(
                error='Coverage analysis limit exceeded',
                detail=f'Repeater directory scan is limited to {MAX_V2_DIRECTORY} entries',
            ), 413
        directory = [dict(row) for row in directory_rows]
        prepared_index = prepare_repeater_index(directory)
        selected_key = parameters['repeater_key']
        if selected_key and prepared_index.get_repeater(selected_key) is None:
            return jsonify(error='Repeater not found in the imported directory'), 404

        clauses = ['kind=?', 'id>?']
        query_parameters = ['packet', parameters['after_id']]
        if parameters['session'] is not None:
            clauses.append('session_id=?')
            query_parameters.append(parameters['session'])
        query_parameters.append(parameters['limit'] + 1)
        rows = connection.execute(
            '''SELECT id,session_id,ts,lat,lon,rssi,snr,payload_hex,node_id
               FROM observations
               WHERE ''' + ' AND '.join(clauses) + '''
               ORDER BY id ASC
               LIMIT ?''',
            query_parameters,
        ).fetchall()

    capped = len(rows) > parameters['limit']
    scanned_rows = rows[:parameters['limit']]
    try:
        data = analyze_coverage(
            [dict(row) for row in scanned_rows],
            prepared_index,
            cell_size_m=parameters['cell_size_m'],
            required_snr_db=parameters['required_snr_db'],
            repeater_key=selected_key,
            include_candidates=parameters['include_candidates'],
        )
    except ValueError as error:
        return jsonify(error='Coverage analysis limit exceeded', detail=str(error)), 413
    last_scanned_id = scanned_rows[-1]['id'] if scanned_rows else None
    data.update({
        'session_filter': parameters['session'],
        'repeater_filter': selected_key,
        'repeater_filter_applies_to': [
            'receptions',
            'attribution',
            'selected_repeater_evidence',
        ],
        'cell_scope': (
            'all_packet_statistics.cells covers every scanned packet observation; '
            'selected_repeater_evidence cells contain only compatible route-hash '
            'candidate receptions, not confirmed coverage'
        ),
        'directory_count': len(directory),
        'scan': {
            'limit': parameters['limit'],
            'limit_semantics': 'maximum packet rows scanned before route filtering',
            'after_id': parameters['after_id'],
            'scanned': len(scanned_rows),
            'returned_receptions': len(data['receptions']),
            'capped': capped,
            'has_more': capped,
            'next_after_id': last_scanned_id if capped else None,
        },
        'diagnostic_mode': parameters['include_candidates'],
    })
    return jsonify(data)


def _decoder_diagnostic_parameters():
    allowed = {'session', 'limit'}
    unknown = set(request.args) - allowed
    if unknown:
        raise ValueError(f"Unknown query parameter: {sorted(unknown)[0]}")

    values = {}
    for name in allowed:
        items = request.args.getlist(name)
        if len(items) > 1:
            raise ValueError(f"{name} must be provided at most once")
        values[name] = items[0] if items else None

    session = values['session']
    if session is not None and (
        not session
        or len(session) > MAX_V2_SESSION_LENGTH
        or any(ord(char) < 32 for char in session)
    ):
        raise ValueError(
            f"session must contain 1 to {MAX_V2_SESSION_LENGTH} printable characters"
        )

    raw_limit = values['limit']
    if raw_limit is None:
        limit = MAX_DECODER_DIAGNOSTIC_LIMIT
    elif (
        len(raw_limit) > 32
        or not raw_limit.isascii()
        or not raw_limit.isdecimal()
    ):
        raise ValueError("limit must be an integer")
    else:
        limit = int(raw_limit)
        if not 1 <= limit <= MAX_DECODER_DIAGNOSTIC_LIMIT:
            raise ValueError(
                f"limit must be between 1 and {MAX_DECODER_DIAGNOSTIC_LIMIT}"
            )
    return {'session': session, 'limit': limit}


@app.get('/api/coverage/v2/decoder-diagnostics')
def coverage_v2_decoder_diagnostics():
    if not TOKEN:
        return jsonify(error='Server upload token not configured'), 503
    if not authorized():
        return jsonify(error='Unauthorized'), 401
    try:
        parameters = _decoder_diagnostic_parameters()
    except ValueError as error:
        return jsonify(error='Invalid decoder diagnostic query', detail=str(error)), 400

    clauses = ['kind=?']
    query_parameters = ['packet']
    if parameters['session'] is not None:
        clauses.append('session_id=?')
        query_parameters.append(parameters['session'])
    query_parameters.append(parameters['limit'])
    with connect_readonly() as connection:
        rows = connection.execute(
            '''SELECT payload_hex FROM observations
               WHERE ''' + ' AND '.join(clauses) + '''
               ORDER BY id ASC
               LIMIT ?''',
            query_parameters,
        ).fetchall()

    strict_accepted = 0
    legacy_accepted = 0
    legacy_only_accepted = 0
    failure_reasons = {}
    formatting_statistics = {
        'observations_with_ascii_whitespace': 0,
        'ascii_whitespace_character_counts': {
            'space': 0,
            'tab': 0,
            'line_feed': 0,
            'carriage_return': 0,
            'vertical_tab': 0,
            'form_feed': 0,
        },
        'odd_text_length_observations': 0,
        'odd_text_length_with_valid_byte_parse_observations': 0,
        'text_over_508_chars_observations': 0,
        'text_over_508_chars_with_1_to_254_bytes': 0,
        'normalized_byte_length_buckets': {
            'empty': 0,
            '1_to_254': 0,
            '255_to_512': 0,
            'over_512': 0,
            'unparseable_or_over_text_limit': 0,
        },
    }
    for row in rows:
        result = diagnose_route(row['payload_hex'])
        if result['strict_valid']:
            strict_accepted += 1
        else:
            reason = result['failure_reason']
            failure_reasons[reason] = failure_reasons.get(reason, 0) + 1
        if result['legacy_accepted']:
            legacy_accepted += 1
            if not result['strict_valid']:
                legacy_only_accepted += 1
        formatting = result['formatting']
        whitespace_counts = formatting['ascii_whitespace_counts']
        if any(whitespace_counts.values()):
            formatting_statistics['observations_with_ascii_whitespace'] += 1
        for name, count in whitespace_counts.items():
            formatting_statistics['ascii_whitespace_character_counts'][name] += count
        normalized_length = formatting['normalized_byte_length']
        if formatting['text_length_odd']:
            formatting_statistics['odd_text_length_observations'] += 1
            if normalized_length is not None:
                formatting_statistics[
                    'odd_text_length_with_valid_byte_parse_observations'
                ] += 1
        if formatting['text_over_508_chars']:
            formatting_statistics['text_over_508_chars_observations'] += 1
            if normalized_length is not None and 1 <= normalized_length <= 254:
                formatting_statistics[
                    'text_over_508_chars_with_1_to_254_bytes'
                ] += 1
        length_bucket = (
            'unparseable_or_over_text_limit'
            if normalized_length is None
            else 'empty' if normalized_length == 0
            else '1_to_254' if normalized_length <= 254
            else '255_to_512' if normalized_length <= 512
            else 'over_512'
        )
        formatting_statistics['normalized_byte_length_buckets'][length_bucket] += 1

    scanned = len(rows)
    return jsonify(
        diagnostic='decoder_validation_comparison',
        read_only=True,
        aggregate_only=True,
        scanned=scanned,
        strict_decoder={
            'accepted_count': strict_accepted,
            'rejected_count': scanned - strict_accepted,
            'failure_reason_counts': dict(sorted(failure_reasons.items())),
        },
        legacy_decoder={
            'accepted_count': legacy_accepted,
            'rejected_count': scanned - legacy_accepted,
            'legacy_only_accepted_count': legacy_only_accepted,
        },
        formatting_statistics=formatting_statistics,
        sample_limit=parameters['limit'],
    )


def lab_data():
    with connect() as c:
        directory = [dict(row) for row in c.execute('SELECT public_key,name FROM repeaters ORDER BY name,public_key')]
        rows = c.execute(
            '''SELECT kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id
            FROM observations
            WHERE kind='packet'
            ORDER BY id DESC LIMIT ?''',
        (MAX_OBSERVATION_SCAN + 1,),
        ).fetchall()
    capped = len(rows) > MAX_OBSERVATION_SCAN
    rows = rows[:MAX_OBSERVATION_SCAN]
    attributed, stats, diagnostics = attribute_receptions(rows, directory)
    return directory, attributed, stats, diagnostics, capped

@app.get('/api/lab/repeaters')
def lab_repeaters():
    directory, _, stats, diagnostics, capped = lab_data()
    repeaters = []
    for repeater in directory:
        counts = stats[repeater['public_key']]
        if counts['observation_count'] <= 0:
            continue
        repeaters.append({
            'public_key': repeater['public_key'],
            'name': repeater['name'],
            **counts,
        })
    repeaters.sort(key=lambda repeater: (-repeater['observation_count'], repeater['name'].casefold(), repeater['public_key']))
    return jsonify(
        repeaters=repeaters,
        empty_message=None if repeaters else 'No repeaters with reception evidence',
        diagnostics=diagnostics,
        scan_capped=capped,
        max_observations=MAX_ESTIMATE_OBSERVATIONS,
    )

@app.get('/api/lab/repeaters/<repeater_key>/receptions')
def lab_repeater_receptions(repeater_key):
    if len(repeater_key) != 64 or any(ch not in '0123456789abcdef' for ch in repeater_key):
        return jsonify(error='repeater_key must be a 64-character lowercase public key'), 400
    directory, attributed, _, diagnostics, capped = lab_data()
    if not any(repeater['public_key'] == repeater_key for repeater in directory):
        return jsonify(error='Repeater not found in the imported directory'), 404
    receptions = attributed.get(repeater_key, [])
    return jsonify(
        receptions=[
            {
                'lat': row['lat'],
                'lon': row['lon'],
                'rssi': row['rssi'],
                'session': row['session_id'],
                'ts': row.get('ts'),
            }
            for row in receptions
        ],
        evidence_diagnostics=diagnostics,
        scan_capped=capped,
    )

@app.post('/api/lab/estimate')
def lab_estimate():
    obj = request.get_json(silent=True)
    if not isinstance(obj, dict):
        return jsonify(error='Expected JSON object'), 400
    if set(obj) - {'repeater_key', 'grid_size'}:
        return jsonify(error='Only repeater_key and grid_size are accepted'), 400
    key = obj.get('repeater_key')
    if not isinstance(key, str) or len(key) != 64 or any(ch not in '0123456789abcdef' for ch in key):
        return jsonify(error='repeater_key must be a 64-character lowercase public key'), 400
    grid_size = obj.get('grid_size', 31)
    if (isinstance(grid_size, bool) or not isinstance(grid_size, int)
            or grid_size < MIN_GRID_SIZE or grid_size > MAX_GRID_SIZE or grid_size % 2 == 0):
        return jsonify(error=f'grid_size must be an odd integer between {MIN_GRID_SIZE} and {MAX_GRID_SIZE}'), 400

    directory, attributed, stats, diagnostics, capped = lab_data()
    names = {repeater['public_key']: repeater['name'] for repeater in directory}
    if key not in names:
        return jsonify(error='Repeater not found in the imported directory'), 404
    receptions = attributed.get(key, [])
    if len(receptions) > MAX_ESTIMATE_OBSERVATIONS:
        analysis = diagnose_observations(receptions)
        return jsonify(
            error='Too many eligible observations',
            detail=f'At most {MAX_ESTIMATE_OBSERVATIONS} eligible observations may be estimated',
            **{
                name: value for name, value in analysis.items()
                if not name.startswith('_')
            },
            evidence_diagnostics=diagnostics,
            scan_capped=capped,
        ), 413

    dem_dir = dem_directory()
    try:
        result = estimate_location(receptions, grid_size=grid_size, dem_dir=dem_dir)
    except InsufficientEvidence as error:
        analysis = error.diagnostics or diagnose_observations(receptions)
        return jsonify(
            error='Insufficient evidence',
            detail=str(error),
            **{
                name: value for name, value in analysis.items()
                if not name.startswith('_')
            },
            evidence_diagnostics=diagnostics,
            scan_capped=capped,
        ), 422
    except EstimationTimeout as error:
        analysis = diagnose_observations(receptions)
        return jsonify(
            error='Estimation limit exceeded',
            detail=str(error),
            **{
                name: value for name, value in analysis.items()
                if not name.startswith('_')
            },
            evidence_diagnostics=diagnostics,
            scan_capped=capped,
        ), 503
    except ValueError as error:
        return jsonify(error=str(error)), 400

    # Deliberately read known coordinates only after the estimator has returned.
    with connect() as c:
        known = c.execute('SELECT lat,lon FROM repeaters WHERE public_key=?', (key,)).fetchone()
    if not known or known['lat'] is None or known['lon'] is None:
        return jsonify(error='Repeater has no known coordinates for validation'), 422
    try:
        known_lat, known_lon = float(known['lat']), float(known['lon'])
    except (TypeError, ValueError):
        return jsonify(error='Repeater has invalid known coordinates for validation'), 422
    if not (math.isfinite(known_lat) and math.isfinite(known_lon) and -90 <= known_lat <= 90 and -180 <= known_lon <= 180):
        return jsonify(error='Repeater has invalid known coordinates for validation'), 422

    error_km = distance_km(
        result['estimated_location']['lat'],
        result['estimated_location']['lon'],
        known_lat,
        known_lon,
    )
    result.update({
        'repeater': {'public_key': key, 'name': names[key]},
        'known_location': {'lat': known_lat, 'lon': known_lon},
        'distance_error_km': error_km,
        'known_location_within_uncertainty': error_km <= result['uncertainty_radius_km'],
        'evidence_attribution': 'unique last-hop hash (probabilistic; not confirmed transmitter identity)',
        'evidence_diagnostics': diagnostics,
        'observation_scan_capped': capped,
        'receptions': [
            {
                'lat': row['lat'],
                'lon': row['lon'],
                'rssi': row['rssi'],
                'session': row['session_id'],
                'ts': row.get('ts'),
            }
            for row in receptions
        ],
    })
    if diagnostics['ambiguous_route_hash']:
        result['warnings'].append(
            f"{diagnostics['ambiguous_route_hash']} receptions had ambiguous route hashes and were excluded."
        )
    if diagnostics['invalid_gps'] or diagnostics['invalid_rssi']:
        result['warnings'].append(
            f"Excluded {diagnostics['invalid_gps']} receptions with invalid GPS and "
            f"{diagnostics['invalid_rssi']} with invalid RSSI."
        )
    if capped:
        result['warnings'].append(f"Evidence scan was capped at {MAX_OBSERVATION_SCAN} most recent observations.")
    return jsonify(result)

@app.post('/api/lab/plan')
def lab_plan():
    raw_document = request.get_json(silent=True)
    coverage_document = (
        raw_document.get('coverage_assessment')
        if isinstance(raw_document, dict)
        else None
    )
    plan_document = (
        {key: value for key, value in raw_document.items() if key != 'coverage_assessment'}
        if isinstance(raw_document, dict)
        else raw_document
    )
    try:
        plan_request = validate_plan_request(plan_document)
        planner_coverage = validate_planner_coverage_request(
            coverage_document, plan_request
        )
    except PlanningLimitError as error:
        return jsonify(error='Planning limit exceeded', detail=str(error)), 413
    except ValueError as error:
        return jsonify(error='Invalid planning or coverage assessment request', detail=str(error)), 400

    connectivity_observation_rows = []
    connectivity_scan_capped = False
    connectivity_observation_count = None
    with connect_readonly() as connection:
        directory_rows = connection.execute(
            'SELECT public_key,name,lat,lon FROM repeaters ORDER BY name,public_key LIMIT 10001'
        ).fetchall()
        observation_rows = connection.execute(
            '''SELECT kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id
               FROM (SELECT id,kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id
                     FROM observations
                     WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?
                     ORDER BY id DESC LIMIT ?)
               ORDER BY id ASC''',
            (plan_request['area']['south'], plan_request['area']['north'],
             plan_request['area']['west'], plan_request['area']['east'], MAX_PLANNING_ROWS + 1),
        ).fetchall()
        if plan_request["include_connectivity"]:
            connectivity_observation_rows = connection.execute(
                '''SELECT id,kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id
                   FROM (
                       SELECT id,kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id
                       FROM observations
                       WHERE kind='packet'
                         AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?
                       ORDER BY id DESC
                       LIMIT ?
                   )
                   ORDER BY id ASC''',
                (plan_request['area']['south'], plan_request['area']['north'],
                 plan_request['area']['west'], plan_request['area']['east'],
                 MAX_CONNECTIVITY_DIAGNOSTIC_OBSERVATIONS + 1),
            ).fetchall()
            if (
                   len(connectivity_observation_rows)
                   <= MAX_CONNECTIVITY_DIAGNOSTIC_OBSERVATIONS
            ):
                   connectivity_observation_count = len(
                       connectivity_observation_rows
                   )
    if len(directory_rows) > 10_000:
        return jsonify(error='Planning limit exceeded', detail='Repeater directory scan is limited to 10000 entries'), 413
    scan_capped = len(observation_rows) > MAX_PLANNING_ROWS
    rows = [dict(row) for row in observation_rows[:MAX_PLANNING_ROWS]]
    directory = [dict(row) for row in directory_rows]
    connectivity_scan_capped = (
        len(connectivity_observation_rows)
        > MAX_CONNECTIVITY_DIAGNOSTIC_OBSERVATIONS
    )
    connectivity_observation_rows = [
        dict(row)
        for row in connectivity_observation_rows[
            :MAX_CONNECTIVITY_DIAGNOSTIC_OBSERVATIONS
        ]
    ]
    try:
        result = plan_repeater_sites(
            rows,
            directory,
            plan_request,
            dem_dir=dem_directory(),
            connectivity_rows=(
                connectivity_observation_rows
                if plan_request["include_connectivity"]
                else None
            ),
            connectivity_scan_capped=connectivity_scan_capped,
            connectivity_observation_count=connectivity_observation_count,
        )
    except PlanningLimitError as error:
        return jsonify(error='Planning limit exceeded', detail=str(error)), 413
    except (OSError, ValueError) as error:
        return jsonify(error='Planning failed', detail=str(error)), 400
    result['observed_repeaters']['scan_capped'] = scan_capped
    if scan_capped:
        result['observed_repeaters']['status'] = 'partial'
    result['observation_scan_capped'] = scan_capped
    if scan_capped:
        result['evidence_warnings'] = [
            f"Only the most recent {MAX_PLANNING_ROWS} observations within the selected area were considered."
        ]
    else:
        result['evidence_warnings'] = []
    if planner_coverage is not None:
        selected_coordinates = planner_coverage['candidate_coordinates']
        selected_candidate = next(
            (
                candidate
                for candidate in result['candidates']
                if (candidate['lat'], candidate['lon']) == selected_coordinates
            ),
            None,
        )
        if selected_candidate is None:
            return jsonify(
                error='Selected planner candidate not found',
                detail='Choose a candidate returned by this planning request',
            ), 422
        try:
            assessment_result = run_coverage_assessment(
                planner_coverage['request'],
                directory_rows=directory,
            )
        except PlanningLimitError as error:
            return jsonify(
                error='Coverage assessment limit exceeded', detail=str(error)
            ), 413
        except CoverageAssessmentDirectoryError as error:
            return jsonify(
                error='Selected active repeater unavailable', detail=str(error)
            ), 422
        except OSError:
            app.logger.exception(
                'Planner coverage assessment could not access terrain data'
            )
            return jsonify(
                error='Coverage assessment terrain data unavailable'
            ), 503
        except (TypeError, ValueError) as error:
            message = str(error)
            if any(
                marker in message.casefold()
                for marker in ('exceeds the', 'work limit', 'item limit', 'cell limit')
            ):
                return jsonify(
                    error='Coverage assessment limit exceeded', detail=message
                ), 413
            return jsonify(
                error='Coverage assessment failed', detail=message
            ), 400
        selected_candidate['legacy_score'] = selected_candidate['score']
        result['coverage_assessment'] = {
            'candidate': {
                'lat': selected_candidate['lat'],
                'lon': selected_candidate['lon'],
                'legacy_score': selected_candidate['legacy_score'],
            },
            'result': assessment_result,
            'note': (
                'Coverage diagnostics are separate from and do not alter the '
                'legacy planner score.'
            ),
        }
    return jsonify(result)


@app.post('/api/lab/stage-b/assess-shortlist')
def lab_stage_b_shortlist():
    """Opt-in coverage-aware assessment of sites returned by the legacy planner.

    Client supplies the legacy planner candidate list and explicit assessment
    configuration. This endpoint does not alter /api/lab/plan or claim that
    directory repeaters are active. Results are experimental, not verified links.
    """
    from stage_b_assessment_runner import assess_and_rank_shortlist

    document = request.get_json(silent=True)
    if not isinstance(document, dict) or set(document) != {'candidates', 'assessment'}:
        return jsonify(error='Expected candidates and assessment objects'), 400
    supplied = document['candidates']
    if not isinstance(supplied, list) or not 1 <= len(supplied) <= 5:
        return jsonify(error='Select 1 to 5 planner candidates'), 400
    if not isinstance(document['assessment'], dict):
        return jsonify(error='Assessment settings must be an object'), 400
    # The existing request validator is authoritative for all RF/grid limits.
    # A placeholder proposed site is supplied only to validate shared settings.
    try:
        proposed = document['assessment'].get('proposed_repeater')
        if not isinstance(proposed, dict):
            raise ValueError('Assessment must contain proposed_repeater settings')
        shortlist = []
        for index, item in enumerate(supplied):
            if not isinstance(item, dict) or set(item) - {'rank', 'lat', 'lon', 'score'}:
                raise ValueError('Candidates must be planner rank, lat, lon and score')
            rank = item.get('rank')
            if isinstance(rank, bool) or not isinstance(rank, int) or not 1 <= rank <= 441:
                raise ValueError('Invalid planner candidate rank')
            score = item.get('score')
            if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score) or not 0 <= score <= 100:
                raise ValueError('Invalid legacy candidate score')
            lat, lon = item.get('lat'), item.get('lon')
            if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in (lat, lon)):
                raise ValueError('Invalid candidate coordinates')
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError('Candidate coordinates outside valid range')
            shortlist.append({'candidate_id': f'planner-rank-{rank}',
                              'coordinates': [lat, lon],
                              'antenna_height_m': proposed.get('antenna_height_m'),
                              'radio_profile': proposed.get('radio_profile'),
                              'legacy_score': score})
        if len({site['candidate_id'] for site in shortlist}) != len(shortlist):
            raise ValueError('Duplicate planner ranks')
        settings = validate_coverage_assessment_request(document['assessment'])
        # A selected active scenario must be explicit, never inferred from the directory.
        directory_rows = None
        if settings['active_repeater_ids']:
            with closing(connect_readonly()) as connection:
                directory_rows = connection.execute(
                    'SELECT public_key,name,lat,lon FROM repeaters ORDER BY public_key LIMIT ?',
                    (MAX_ASSESSMENT_DIRECTORY_SCAN + 1,),
                ).fetchall()
            if len(directory_rows) > MAX_ASSESSMENT_DIRECTORY_SCAN:
                raise PlanningLimitError('Repeater directory scan limit exceeded')
        datasets, terrain_status, terrain_warning = _open_dem(dem_directory())
        try:
            shared = dict(directory_rows=directory_rows, datasets=datasets,
                          terrain_status=terrain_status, terrain_warning=terrain_warning,
                          budget=create_terrain_work_budget(maximum=COVERAGE_TERRAIN_WORK_UNITS),
                          deadline=time.monotonic() + COVERAGE_ASSESSMENT_TIME_LIMIT_SECONDS,
                          existing_state_cache={})
            output = assess_and_rank_shortlist(settings, shortlist, run_coverage_assessment,
                                               shared_kwargs=shared, count=len(shortlist),
                                               per_candidate_path_limit=min(settings['max_path_evaluations'],
                                                   max(1, MAX_COVERAGE_COMPARISON_PATH_EVALUATIONS // len(shortlist))))
        finally:
            for dataset in datasets:
                dataset.close()
        # Avoid exposing per-cell geometries in this experimental summary.
        output.pop('comparison', None)
        return jsonify(output)
    except PlanningLimitError as error:
        return jsonify(error='Stage B assessment limit exceeded', detail=str(error)), 413
    except CoverageAssessmentDirectoryError as error:
        return jsonify(error='Active repeater scenario unavailable', detail=str(error)), 422
    except (ValueError, TypeError, KeyError) as error:
        return jsonify(error='Invalid Stage B assessment request', detail=str(error)), 400
    except OSError:
        app.logger.exception('Stage B terrain unavailable')
        return jsonify(error='Stage B terrain unavailable'), 503


@app.post('/api/lab/connections')
def lab_candidate_connections():
    try:
        connection_request = validate_connection_request(request.get_json(silent=True))
    except PlanningLimitError as error:
        return jsonify(error='Planning limit exceeded', detail=str(error)), 413
    except ValueError as error:
        return jsonify(error='Invalid connection request', detail=str(error)), 400

    with connect() as connection:
        directory_rows = connection.execute(
            'SELECT public_key,name,lat,lon FROM repeaters ORDER BY name LIMIT 10001'
        ).fetchall()
    if len(directory_rows) > 10_000:
        return jsonify(
            error='Planning limit exceeded',
            detail='Repeater directory scan is limited to 10000 entries',
        ), 413
    try:
        result = assess_candidate_connections(
            connection_request['candidate'],
            [dict(row) for row in directory_rows],
            connection_request,
            dem_dir=dem_directory(),
        )
    except (OSError, ValueError) as error:
        return jsonify(error='Connection assessment failed', detail=str(error)), 400
    return jsonify(result)


@app.post('/api/lab/coverage-assessment')
def lab_coverage_assessment():
    try:
        assessment_request = validate_coverage_assessment_request(
            request.get_json(silent=True)
        )
    except PlanningLimitError as error:
        return jsonify(error='Coverage assessment limit exceeded', detail=str(error)), 413
    except ValueError as error:
        return jsonify(error='Invalid coverage assessment request', detail=str(error)), 400

    try:
        from crc_engine_config import native_site_scope, site_work_budget
        with native_site_scope():
            result = run_coverage_assessment(assessment_request, budget=site_work_budget(COVERAGE_TERRAIN_WORK_UNITS))
    except PlanningLimitError as error:
        return jsonify(error='Coverage assessment limit exceeded', detail=str(error)), 413
    except CoverageAssessmentDirectoryError as error:
        return jsonify(
            error='Selected active repeater unavailable', detail=str(error)
        ), 422
    except (TypeError, ValueError) as error:
        message = str(error)
        if any(
            marker in message.casefold()
            for marker in ('exceeds the', 'work limit', 'item limit', 'cell limit')
        ):
            return jsonify(
                error='Coverage assessment limit exceeded',
                detail=message,
            ), 413
        return jsonify(
            error='Coverage assessment failed',
            detail=message,
        ), 400
    except OSError:
        app.logger.exception('Coverage assessment could not access terrain data')
        return jsonify(error='Coverage assessment terrain data unavailable'), 503
    return jsonify(result)


# D3-dev.4: bounded, read-only, opt-in confidence inspection of a proposed
# repeater scenario. No inference of RF absence from missing packet receptions.
D3_UI_MAX_CELLS = 200
# Smaller cells keep the same 200-cell / 400-path budget by covering a smaller area.
D3_UI_CELL_SIZES_M = (1000, 500, 250)
D3_UI_OBSERVATION_LIMIT = 10000


@app.post('/api/d3/coverage-confidence')
def d3_coverage_confidence():
    try:
        document = request.get_json(silent=True)
        settings = validate_coverage_assessment_request(document)
        if settings['active_repeater_ids'] is not None:
            raise ValueError('D3 map confidence supports only an unconnected proposed-site scenario')
        if settings['cell_size_m'] not in D3_UI_CELL_SIZES_M:
            raise ValueError('D3 map confidence uses a 1000, 500 or 250 m RF grid')
        if settings['max_cells'] > D3_UI_MAX_CELLS or settings['max_path_evaluations'] > 400:
            raise PlanningLimitError('D3 map confidence exceeds the bounded RF assessment limits')
        boundary = settings['boundary']
        if not isinstance(boundary, dict) or not all(k in boundary for k in ('south','north','west','east')):
            raise ValueError('D3 map confidence requires a bounding box')
        # Reconstruct the exact model grid. The D3 spatial helper validates
        # its projection, cell IDs, boundary and clipped areas before joining.
        grid = generate_coverage_grid(boundary, settings['cell_size_m'],
                                      max_cells=D3_UI_MAX_CELLS)
    except PlanningLimitError as error:
        return jsonify(error='D3 limit exceeded', detail=str(error)), 413
    except (TypeError, ValueError) as error:
        return jsonify(error='Invalid D3 confidence request', detail=str(error)), 400

    try:
        model = run_coverage_assessment(settings)
        if len(model['cells']) != grid['cell_count']:
            raise ValueError('RF model cells do not match the requested grid')
        with closing(connect_readonly()) as db:
            rows, sample = load_bounded_observations(db, boundary,
                                                     D3_UI_OBSERVATION_LIMIT)
        # A complete database query only means no truncation *within the
        # requested bounds*. It is not proof that packets were transmitted.
        completeness = 'partial' if sample['sampled'] else 'complete'
        result = assess_spatial_coverage(
            grid, model['cells'], rows, boundary=boundary,
            scan_completeness=completeness)
    except (PlanningLimitError, ValueError) as error:
        return jsonify(error='D3 assessment unavailable', detail=str(error)), 413
    except OSError:
        app.logger.exception('D3 confidence could not read terrain or observations')
        return jsonify(error='D3 terrain or evidence unavailable'), 503

    geometry = {f"{c['cell_id'][0]},{c['cell_id'][1]}": c['geometry']
                for c in model['cells']}
    for cell in result['cells']:
        cell['geometry'] = geometry[cell['cell_id']]
    result['model_status'] = model['status']
    result['model_computation_limits'] = model.get('computation_limits', {}).get('status')
    result['assessment'] = {
        'cell_size_m': settings['cell_size_m'],
        'proposed_height_m': settings['proposed_repeater']['antenna_height_m'],
        'proposed_coordinates': settings['proposed_repeater']['coordinates'],
        'scenario': 'hypothetical_proposed_site_not_verified',
        'active_repeater_scenario': 'unknown',
    }
    result['summary']['observation_scan'] = {
        'sampled': sample['sampled'], 'rows_used': sample['rows_used'],
        'row_limit': sample['row_limit'], 'strategy': sample['strategy'],
    }
    result['limitations'].append(
        'The displayed RF model is a hypothetical site at the selected map centre, not measured or authenticated repeater coverage.')
    return jsonify(result)


@app.get('/api/lab/coverage-assessment/repeaters')
def lab_coverage_assessment_repeaters():
    """Repeaters to show and compare on the planner map: only ones that still exist."""
    with closing(connect_readonly()) as connection:
        rows = connection.execute(
            '''SELECT public_key,name,lat,lon
               FROM repeaters
               ORDER BY public_key
               LIMIT ?''',
            (MAX_ASSESSMENT_DIRECTORY_SCAN + 1,),
        ).fetchall()
        working = working_repeaters(connection)
    if len(rows) > MAX_ASSESSMENT_DIRECTORY_SCAN:
        return jsonify(
            error='Coverage assessment limit exceeded',
            detail=(
                'Repeater directory scan is limited to '
                f'{MAX_ASSESSMENT_DIRECTORY_SCAN} entries'
            ),
        ), 413
    if working:
        rows = [row for row in rows if row['public_key'] in working.all]
    repeaters = []
    unavailable_coordinates = 0
    for row in rows:
        try:
            latitude, longitude = float(row['lat']), float(row['lon'])
        except (OverflowError, TypeError, ValueError):
            unavailable_coordinates += 1
            continue
        if not (
            math.isfinite(latitude)
            and math.isfinite(longitude)
            and -90 <= latitude <= 90
            and -180 <= longitude <= 180
        ):
            unavailable_coordinates += 1
            continue
        repeaters.append({
            'public_key': row['public_key'],
            'name': row['name'],
            'lat': latitude,
            'lon': longitude,
        })
    repeaters.sort(
        key=lambda repeater: (
            repeater['name'].casefold(),
            repeater['public_key'],
        )
    )
    return jsonify(
        repeaters=repeaters,
        directory_count=len(rows),
        repeaters_with_valid_coordinates=len(repeaters),
        unavailable_coordinate_count=unavailable_coordinates,
        max_active_repeaters=MAX_EXISTING_REPEATERS,
    )


@app.post('/api/lab/coverage-assessment/compare')
def lab_coverage_assessment_compare():
    try:
        comparison = validate_coverage_comparison_request(
            request.get_json(silent=True)
        )
    except PlanningLimitError as error:
        return jsonify(error='Coverage comparison limit exceeded', detail=str(error)), 413
    except ValueError as error:
        return jsonify(error='Invalid coverage comparison request', detail=str(error)), 400

    assessment_request = comparison['assessment_request']
    directory_rows = None
    if assessment_request['active_repeater_ids']:
        try:
            with closing(connect_readonly()) as connection:
                directory_rows = connection.execute(
                    '''SELECT public_key,name,lat,lon
                       FROM repeaters
                       ORDER BY public_key
                       LIMIT ?''',
                    (MAX_ASSESSMENT_DIRECTORY_SCAN + 1,),
                ).fetchall()
        except sqlite3.Error:
            app.logger.exception('Coverage comparison could not read repeater directory')
            return jsonify(error='Repeater directory unavailable'), 503
        if len(directory_rows) > MAX_ASSESSMENT_DIRECTORY_SCAN:
            return jsonify(
                error='Coverage comparison limit exceeded',
                detail=(
                    'Repeater directory scan is limited to '
                    f'{MAX_ASSESSMENT_DIRECTORY_SCAN} entries'
                ),
            ), 413

    try:
        datasets, terrain_status, terrain_warning = _open_dem(dem_directory())
    except OSError:
        app.logger.exception('Coverage comparison could not open terrain data')
        return jsonify(error='Coverage assessment terrain data unavailable'), 503
    from crc_engine_config import site_work_budget
    shared_budget = site_work_budget(COVERAGE_TERRAIN_WORK_UNITS)
    deadline = time.monotonic() + COVERAGE_ASSESSMENT_TIME_LIMIT_SECONDS
    assessments = []
    existing_state_cache = {}
    try:
        from crc_engine_config import native_site_scope
        with native_site_scope():
            for candidate in comparison['candidates']:
                candidate_request = dict(assessment_request)
                candidate_request['proposed_repeater'] = {
                    'coordinates': candidate['coordinates'],
                    'antenna_height_m': candidate['antenna_height_m'],
                    'radio_profile': candidate['radio_profile'],
                }
                candidate_request['max_path_evaluations'] = comparison[
                    'per_candidate_path_limit'
                ]
                result = run_coverage_assessment(
                    candidate_request,
                    directory_rows=directory_rows,
                    datasets=datasets,
                    terrain_status=terrain_status,
                    terrain_warning=terrain_warning,
                    budget=shared_budget,
                    deadline=deadline,
                    existing_state_cache=existing_state_cache,
                )
                assessments.append({
                    'candidate_id': candidate['candidate_id'],
                    'coordinates': list(candidate['coordinates']),
                    'assessment': result,
                    'local_footprint_area_m2': result[
                        'proposed_local_pass_area_m2'
                    ],
                    'existing_overlap_area_m2': result[
                        'existing_proposed_overlap_area_m2'
                    ],
                    'definite_additional_local_area_m2': result[
                        'definite_modelled_additional_local_area_m2'
                    ],
                    'unresolved_candidate_pass_area_m2': result[
                        'unresolved_candidate_pass_area_m2'
                    ],
                    'conditional_network_connected_additional_area_m2': result[
                        'conditional_network_connected_additional_area_m2'
                    ],
                    'network_connected_gain_status': result[
                        'network_connected_gain_status'
                    ],
                    'candidate_backhaul': result['candidate_backhaul'],
                    'existing_unknown_area_m2': result['existing_unknown_area_m2'],
                    'existing_unassessed_area_m2': result[
                        'existing_unassessed_area_m2'
                    ],
                    'proposed_local_unknown_area_m2': result[
                        'proposed_local_unknown_area_m2'
                    ],
                    'proposed_local_unassessed_area_m2': result[
                        'proposed_local_unassessed_area_m2'
                    ],
                })
    except PlanningLimitError as error:
        return jsonify(error='Coverage comparison limit exceeded', detail=str(error)), 413
    except CoverageAssessmentDirectoryError as error:
        return jsonify(
            error='Selected active repeater unavailable', detail=str(error)
        ), 422
    except OSError:
        app.logger.exception('Coverage comparison could not access terrain data')
        return jsonify(error='Coverage assessment terrain data unavailable'), 503
    except (TypeError, ValueError) as error:
        return jsonify(error='Coverage comparison failed', detail=str(error)), 400
    finally:
        for dataset in datasets:
            dataset.close()

    total_path_evaluations = sum(
        result['assessment']['path_evaluations']
        for result in assessments
    )
    complete = all(
        result['assessment']['computation_limits']['status'] == 'not_reached'
        for result in assessments
    )
    return jsonify({
        'result_type': 'conditional_modelled_coverage_comparison',
        'comparison_complete': complete,
        'candidate_count': len(assessments),
        'total_assessment_area_m2': assessments[0]['assessment'][
            'total_assessment_area_m2'
        ],
        'total_path_evaluations': total_path_evaluations,
        'computation_limits': {
            'status': (
                'not_reached'
                if complete
                else 'one_or_more_candidate_assessments_incomplete'
            ),
            'max_total_path_evaluations': comparison[
                'max_total_path_evaluations'
            ],
            'per_candidate_path_limit': comparison[
                'per_candidate_path_limit'
            ],
            'path_evaluations': total_path_evaluations,
            'terrain_work_remaining': shared_budget.remaining,
            'deadline_is_monotonic_time': True,
        },
        'candidates': assessments,
        'ranking': None,
        'note': (
            'Candidate results are ordered by candidate_id and are not ranked. '
            'Unknown and unassessed areas are not treated as failures; all areas '
            'are conditional modelled screening estimates.'
        ),
        'confirmed_coverage_or_ack_probability': False,
    })


@app.get('/api/lab/terrain/hillshade.png')
def lab_terrain_hillshade():
    bounds = {}
    for name in ('south', 'west', 'north', 'east'):
        values = request.args.getlist(name)
        if len(values) != 1:
            return jsonify(error='Invalid hillshade bounds', detail='Provide one value for each area bound'), 400
        try:
            bounds[name] = float(values[0])
        except ValueError:
            return jsonify(error='Invalid hillshade bounds', detail='Area bounds must be finite numbers'), 400
    try:
        validated = validate_plan_request({'area': bounds})
    except PlanningLimitError as error:
        return jsonify(error='Hillshade area exceeds limits', detail=str(error)), 413
    except ValueError as error:
        return jsonify(error='Invalid hillshade bounds', detail=str(error)), 400

    datasets, _, _ = _open_dem(dem_directory())
    if not datasets:
        return jsonify(error='Terrain unavailable', detail='No local DEM data is available'), 404

    try:
        import numpy as np
        from rasterio.enums import Resampling
        from rasterio.transform import from_bounds
        from rasterio.vrt import WarpedVRT

        area = validated['area']
        width = height = 256
        transform = from_bounds(
            area['west'], area['south'], area['east'], area['north'], width, height
        )
        elevation = np.full((height, width), np.nan, dtype=np.float32)
        for dataset in datasets:
            with WarpedVRT(
                dataset,
                crs='EPSG:4326',
                transform=transform,
                width=width,
                height=height,
                resampling=Resampling.bilinear,
                nodata=np.nan,
            ) as warped:
                sampled = warped.read(1, masked=True)
                values = np.asarray(sampled.data, dtype=np.float32)
                valid = ~np.ma.getmaskarray(sampled) & np.isfinite(values) & ~np.isfinite(elevation)
                elevation[valid] = values[valid]
        valid = np.isfinite(elevation)
        coverage = float(valid.mean())
        if not valid.any():
            return jsonify(error='Terrain unavailable', detail='The local DEM does not cover this area'), 422

        # Placeholder zeros never enter rendered gradients: any stencil touching nodata is transparent.
        gradient_surface = np.where(valid, elevation, 0)
        mid_lat = (area['south'] + area['north']) / 2
        pixel_x_m = max(
            1.0,
            111_320 * math.cos(math.radians(mid_lat)) * (area['east'] - area['west']) / width,
        )
        pixel_y_m = max(1.0, 111_132 * (area['north'] - area['south']) / height)
        gradient_y, gradient_x = np.gradient(gradient_surface, pixel_y_m, pixel_x_m)
        shade_valid = valid.copy()
        shade_valid[1:, :] &= valid[:-1, :]
        shade_valid[:-1, :] &= valid[1:, :]
        shade_valid[:, 1:] &= valid[:, :-1]
        shade_valid[:, :-1] &= valid[:, 1:]
        slope = np.arctan(np.hypot(gradient_x, gradient_y))
        aspect = np.arctan2(-gradient_x, gradient_y)
        altitude = math.radians(45)
        azimuth = math.radians(315)
        illumination = (
            math.sin(altitude) * np.cos(slope)
            + math.cos(altitude) * np.sin(slope) * np.cos(azimuth - aspect)
        )
        shade = np.clip((illumination + 1) / 2, 0, 1)
        grayscale = np.round(shade * 255).astype(np.uint8)
        rgba = np.dstack((grayscale, grayscale, grayscale, shade_valid.astype(np.uint8) * 170))
        scanlines = b''.join(b'\x00' + rgba[row].tobytes() for row in range(height))

        import struct
        import zlib

        def chunk(name, data):
            payload = name + data
            return struct.pack('!I', len(data)) + payload + struct.pack('!I', zlib.crc32(payload) & 0xFFFFFFFF)

        png = (
            b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('!2I5B', width, height, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(scanlines))
            + chunk(b'IEND', b'')
        )
        response = Response(png, mimetype='image/png')
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-DEM-Coverage-Percent'] = f'{coverage * 100:.1f}'
        return response
    except (ImportError, OSError, ValueError) as error:
        return jsonify(error='Terrain rendering failed', detail=type(error).__name__), 500
    finally:
        for dataset in datasets:
            dataset.close()

# Primary C3 planning route; legacy assessment routes are retained as RF dependencies
# during the controlled UI migration, not exposed as alternative planners.
from stage_c3_planner_endpoint import register_c3_planner
register_c3_planner(
    app, database_path=DB,
    validate_assessment=validate_coverage_assessment_request,
    open_terrain=_open_dem, terrain_directory=dem_directory,
    assess_coverage=run_coverage_assessment,
)

# Selected C3 sites reuse the existing bounded terrain/Fresnel/RF backhaul engine.
from stage_c3_backhaul_endpoint import register_c3_backhaul
register_c3_backhaul(
    app, connect_readonly=connect_readonly, dem_directory=dem_directory,
    authorized=authorized,
)

# Stage B3 opt-in search: independent of the legacy planning endpoint.
from stage_b_search_endpoint import register_stage_b_search
register_stage_b_search(
    app, connect_readonly=connect_readonly,
    validate_coverage_assessment_request=validate_coverage_assessment_request,
    run_coverage_assessment=run_coverage_assessment,
    open_dem=_open_dem, dem_directory=dem_directory,
    create_terrain_work_budget=create_terrain_work_budget,
    terrain_work_units=COVERAGE_TERRAIN_WORK_UNITS,
    time_limit_seconds=COVERAGE_ASSESSMENT_TIME_LIMIT_SECONDS,
    max_total_paths=MAX_COVERAGE_COMPARISON_PATH_EVALUATIONS,
)

# Stage B3.8: optional same-assumption two-site RF comparison.
from stage_b_pair_endpoint import register_stage_b_pair_endpoint
register_stage_b_pair_endpoint(
    app, validate=validate_coverage_assessment_request,
    assess=run_coverage_assessment, open_dem=_open_dem,
    dem_directory=dem_directory, connect_readonly=connect_readonly,
    budget_factory=create_terrain_work_budget,
    terrain_units=COVERAGE_TERRAIN_WORK_UNITS,
    deadline_seconds=COVERAGE_ASSESSMENT_TIME_LIMIT_SECONDS,
    total_paths=MAX_COVERAGE_COMPARISON_PATH_EVALUATIONS,
)

# Stage B4.5a: opt-in single-site RF resolution diagnostic.
from stage_b_resolution_endpoint import register_stage_b_resolution_endpoint
register_stage_b_resolution_endpoint(
    app, validate=validate_coverage_assessment_request,
    assess=run_coverage_assessment, open_dem=_open_dem,
    dem_directory=dem_directory, connect_readonly=connect_readonly,
    budget_factory=create_terrain_work_budget,
    terrain_units=COVERAGE_TERRAIN_WORK_UNITS,
    deadline_seconds=COVERAGE_ASSESSMENT_TIME_LIMIT_SECONDS,
    total_paths=MAX_COVERAGE_COMPARISON_PATH_EVALUATIONS,
)

def _site_request():
    """Validate a manual-site request; return (values, None) or (None, error)."""
    if not request.is_json:
        return None, (jsonify(error='JSON request required'), 415)
    if request.content_length is not None and request.content_length > 4096:
        return None, (jsonify(error='Request too large'), 413)
    try:
        body = request.get_json()
        if not isinstance(body, dict) or set(body) != {'lat','lon','height','gain'}:
            raise ValueError('Expected location, maximum height and gain')
        lat = _assessment_number(body['lat'], 'latitude', -79, 79)
        lon = _assessment_number(body['lon'], 'longitude', -179, 179)
        height, gain = body['height'], body['gain']
        if type(height) not in (int,float) or height not in (3,5,8,10,12) or type(gain) not in (int,float) or gain not in (3,6):
            raise ValueError('Unsupported antenna configuration')
    except (ValueError, TypeError, KeyError) as error:
        return None, (jsonify(error=str(error)), 400)
    return (lat, lon, height, gain), None


def _site_radio(gain):
    return dict(transmit_power_dbm=22, transmit_antenna_gain_dbi=gain,
        receive_antenna_gain_dbi=gain, transmit_system_loss_db=.5,
        receive_system_loss_db=.5, receiver_sensitivity_dbm=-125)


def _site_bounds(datasets, lat, lon):
    """Internal 120 km safety envelope clipped to terrain, not a radio horizon."""
    from rasterio.warp import transform_bounds
    extents = [transform_bounds(ds.crs, 'EPSG:4326', *ds.bounds) for ds in datasets if ds.crs]
    if not extents:
        return None, 'Terrain extent unavailable'
    dy = 120 / 111.195
    dx = dy / max(.1, math.cos(math.radians(lat)))
    bounds = dict(south=max(-79,lat-dy,min(e[1] for e in extents)),
                  north=min(79,lat+dy,max(e[3] for e in extents)),
                  west=max(-179,lon-dx,min(e[0] for e in extents)),
                  east=min(179,lon+dx,max(e[2] for e in extents)))
    if not bounds['south'] < lat < bounds['north'] or not bounds['west'] < lon < bounds['east']:
        return None, 'Selected site outside available terrain extent'
    return bounds, None


def _site_survey_evidence(bounds, centre, datasets, budget, deadline):
    """Heard repeaters near a site and their survey-corrected radio profiles."""
    from stage_c3_assessment_service import (heard_repeaters_near, load_calibration_packets,
        calibrate_existing_profiles)
    from repeater_planner import _los_analysis
    radio = _site_radio
    with closing(connect_readonly()) as db:
        directory = [dict(r) for r in db.execute('SELECT public_key,name,lat,lon FROM repeaters ORDER BY public_key LIMIT 10001')]
        if len(directory)>10000:
            raise ValueError('Directory scan limit reached')
        matcher = load_matcher(db, directory)
        ids, network, sampling = heard_repeaters_near(db,directory,bounds,centre,matcher,limit=8)
        packets, calibration_sampling = load_calibration_packets(db,bounds,directory,ids,matcher=matcher)
    settings = dict(existing_radio_profiles={k:radio(3) for k in ids},receiver_radio_profile=radio(3),radio_frequency_mhz=869.618)
    calibration_deadline = min(deadline,time.monotonic()+1.5)
    def terrain_loss(rec, y, x):
        if not budget.check_deadline(calibration_deadline):
            return None
        return _los_analysis(datasets,(float(rec['lat']),float(rec['lon'])),(y,x),10,2,
            radio_frequency_mhz=869.618,budget=budget,deadline=calibration_deadline).get('basic_transmission_loss_db')
    profiles, calibration = calibrate_existing_profiles(packets,directory,ids,settings,bounds,terrain_loss=terrain_loss,matcher=matcher)
    return dict(directory=directory, ids=ids, network=network, profiles=profiles,
                calibration=calibration, sampling=sampling, calibration_sampling=calibration_sampling)


def _site_type_losses(bounds, centre, config, deadline):
    """Survey-based extra loss for well-placed and in-town repeaters nearby."""
    return _site_survey_context(bounds, centre, config, deadline)['types']


def _site_survey_context(bounds, centre, config, deadline):
    """Heard repeaters nearby and how much weaker they are than terrain predicts."""
    from stage_c3_assessment_service import (heard_repeaters_near, load_calibration_packets,
        calibrate_existing_profiles)
    from site_heatmap import (EVIDENCE_PATHS, EVIDENCE_REPEATERS, native_evidence_losses, site_types)
    with closing(connect_readonly()) as db:
        directory = [dict(r) for r in db.execute('SELECT public_key,name,lat,lon FROM repeaters ORDER BY public_key LIMIT 10001')]
        if len(directory)>10000:
            raise ValueError('Directory scan limit reached')
        matcher = load_matcher(db, directory)
        working, since = working_repeaters(db), repeaters_since(db)
        ids, network, _ = heard_repeaters_near(db,directory,bounds,centre,matcher,limit=EVIDENCE_REPEATERS)
        packets, _ = load_calibration_packets(db,bounds,directory,ids,matcher=matcher,max_paths=EVIDENCE_PATHS)
    losses = native_evidence_losses(config,packets,directory,matcher,869.618,min(deadline,time.monotonic()+3))
    settings = dict(existing_radio_profiles={k:_site_radio(3) for k in ids},
                    receiver_radio_profile=_site_radio(3),radio_frequency_mhz=869.618)
    profiles, calibration = calibrate_existing_profiles(packets,directory,ids,settings,bounds,matcher=matcher,
        max_paths=EVIDENCE_PATHS,
        terrain_loss=lambda rec,y,x: losses.get((rec['public_key'],y,x)))
    names = {r['public_key']:r['name'] for r in network['selected_repeaters']}
    return dict(types=site_types(calibration, names), directory=directory, working=working, since=since, matcher=matcher,
                network=dict(network, existing_radio_profiles=profiles, coverage_calibration=calibration))


def _signal_plan_request():
    """Validated planning area, height, gain and site type, or an error response."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or set(body) != {'area','height','gain','site_type'} or not isinstance(body['area'], dict):
        return None, (jsonify(error='Expected area, height, gain and site_type'), 400)
    area = body['area']
    if set(area) != {'south','west','north','east'} or any(
            type(v) not in (int,float) or not math.isfinite(v) for v in area.values()):
        return None, (jsonify(error='Invalid planning area'), 400)
    if not (-79 <= area['south'] < area['north'] <= 79 and -180 <= area['west'] < area['east'] <= 180):
        return None, (jsonify(error='Invalid planning area'), 400)
    tall = (area['north']-area['south'])*111.195
    wide = (area['east']-area['west'])*111.195*math.cos(math.radians((area['south']+area['north'])/2))
    if tall > 120 or wide > 120 or tall*wide > 10000:
        return None, (jsonify(error='Planning area too large', detail='Choose an area up to 120 km across.'), 400)
    if (type(body['height']) is not int or body['height'] not in (3,5,8,10,12) or type(body['gain']) is not int
            or body['gain'] not in (3,6) or body['site_type'] not in ('open','town')):
        return None, (jsonify(error='Unsupported height, gain or site type'), 400)
    return body, None


@app.post('/api/lab/plan/signal')
def lab_signal_plan():
    """Sites that would give good signal where drives found it weak."""
    from stage_c3_planner_endpoint import _busy
    from crc_engine_config import EngineConfig
    from signal_planner import ASSUMED_EXTRA_LOSS_DB, PlannerBusy, existing_repeaters, native_simulator, plan
    body, failure = _signal_plan_request()
    if failure:
        return failure
    if os.environ.get('RF_PROPAGATION_MODEL') != 'crc_p1812' or os.environ.get('RF_CRC_ENGINE') != 'full':
        return jsonify(error='This planner requires the native radio engine', code='native_required'), 422
    if not _busy.acquire(blocking=False):
        return jsonify(error='Planner busy; try again'), 429
    datasets = []
    try:
        datasets, _, warning = _open_dem(dem_directory())
        if not datasets:
            return jsonify(error='Terrain unavailable', detail=warning), 422
        area, deadline = body['area'], time.monotonic()+35
        centre = (area['south']+area['north'])/2, (area['west']+area['east'])/2
        bounds, problem = _site_bounds(datasets, *centre)
        if problem:
            return jsonify(error='The middle of this area is outside your terrain data'), 422
        config = EngineConfig.from_env()
        survey = _site_survey_context(bounds, centre, config, deadline)
        directory, working = survey['directory'], survey['working']
        # Keep clear of every repeater that exists, but only promise a link to one that
        # has been heard, on repeated drives or by kingnode's radio.
        heard = set(survey['network']['selected_ids']) | (working.heard if working else set())
        with closing(connect_readonly()) as db:
            rows = [dict(r) for r in db.execute(
                "SELECT kind,ts,lat,lon,rssi,payload_hex FROM observations WHERE lat BETWEEN ? AND ? "
                "AND lon BETWEEN ? AND ? AND kind IN ('packet','track') "
                "AND julianday(ts) BETWEEN julianday('now','-180 days') AND julianday('now','+1 day') "
                "ORDER BY id DESC LIMIT 200000", (area['south'],area['north'],area['west'],area['east']))]
        basis = survey['types'].get(body['site_type'])
        here, walker = _site_radio(body['gain']), _site_radio(3)
        sent = here['transmit_power_dbm'] + here['transmit_antenna_gain_dbi'] - here['transmit_system_loss_db']
        level = sent + walker['receive_antenna_gain_dbi'] - walker['receive_system_loss_db']
        report = plan(rows, survey['matcher'], existing_repeaters(directory, area, working),
                      {r['public_key']: r['name'] for r in directory}, datasets, area,
                      native_simulator(config, 869.618), height_m=body['height'],
                      gains=dict(walker=level, repeater=level),
                      extra_loss_db=basis['extra_loss_db'] if basis else ASSUMED_EXTRA_LOSS_DB[body['site_type']],
                      deadline=deadline, linkable=heard, since=survey['since'])
        return jsonify(**report, extra_loss_basis=basis['repeaters'] if basis else None,
                       network_aware=survey['network'], verified_connectivity=False)
    except PlannerBusy as error:
        return jsonify(error=str(error)), 503
    except (ValueError, TypeError, KeyError) as error:
        return jsonify(error='Planning unavailable', detail=str(error)), 422
    except Exception:
        app.logger.exception('Signal planner failed')
        return jsonify(error='Planning unavailable'), 503
    finally:
        try:
            for ds in datasets:
                ds.close()
        finally:
            _busy.release()


@app.post('/api/lab/site-heatmap')
def lab_site_heatmap():
    """Predicted signal around one proposed site, for the coverage picture."""
    from stage_c3_planner_endpoint import _busy
    from crc_engine_config import EngineConfig
    from site_heatmap import HeatmapUnavailable, encode, native_signal_grid
    values, failure = _site_request()
    if failure:
        return failure
    lat, lon, height, gain = values
    if os.environ.get('RF_PROPAGATION_MODEL') != 'crc_p1812' or os.environ.get('RF_CRC_ENGINE') != 'full':
        return jsonify(error='Coverage map requires the native radio engine'), 422
    if not _busy.acquire(blocking=False):
        return jsonify(error='Planner busy; try again'), 429
    datasets = []
    try:
        datasets, _, warning = _open_dem(dem_directory())
        if not datasets:
            return jsonify(error='Terrain unavailable', detail=warning), 422
        bounds, problem = _site_bounds(datasets, lat, lon)
        if problem:
            return jsonify(error=problem), 422
        deadline = time.monotonic()+30
        config = EngineConfig.from_env()
        types = _site_type_losses(bounds, (lat, lon), config, deadline)
        here, walker = _site_radio(gain), _site_radio(3)
        fixed = (here['transmit_power_dbm'] + here['transmit_antenna_gain_dbi'] - here['transmit_system_loss_db']
                 + walker['receive_antenna_gain_dbi'] - walker['receive_system_loss_db'])
        grid = native_signal_grid(config, lat, lon, height, fixed, 869.618, deadline)
        return jsonify(**encode(grid), site_types=types,
            reliability_reserve_db=float(os.environ.get('RF_CRC_MIN_MARGIN_DB', '10')),
            receiver_height_m=2, assessed_height=height, verified_connectivity=False)
    except HeatmapUnavailable as error:
        return jsonify(error=str(error)), 503
    except (ValueError, TypeError, KeyError) as error:
        return jsonify(error='Coverage map unavailable', detail=str(error)), 422
    except Exception:
        app.logger.exception('Site coverage map failed')
        return jsonify(error='Coverage map unavailable'), 503
    finally:
        try:
            for ds in datasets:
                ds.close()
        finally:
            _busy.release()


@app.post('/api/lab/site-assessment')
def lab_site_assessment():
    """Bounded manual-site assessment using the shared RF engine."""
    from stage_c3_planner_endpoint import _busy
    from stage_c3_assessment_service import _RequestProfileCache
    values, failure = _site_request()
    if failure:
        return failure
    lat, lon, height, gain = values
    if os.environ.get('RF_PROPAGATION_MODEL') != 'crc_p1812':
        return jsonify(error='Site Assessment requires CRC propagation mode'), 422
    if not _busy.acquire(blocking=False):
        return jsonify(error='Planner busy; try again'), 429
    datasets = []
    from contextlib import ExitStack
    from crc_engine_config import native_site_scope
    resources = ExitStack()
    try:
        resources.enter_context(native_site_scope())
        from coverage_screening import screen_radio_path
        datasets, status, warning = _open_dem(dem_directory())
        if not datasets:
            return jsonify(error='Terrain unavailable', detail=warning), 422
        bounds, problem = _site_bounds(datasets, lat, lon)
        if problem:
            return jsonify(error=problem), 422
        deadline = time.monotonic()+25
        profile_cache = _RequestProfileCache()
        allocations = []
        def stage_budget(cap):
            item = create_terrain_work_budget(maximum=cap)
            item.path_sample_limit = 16384
            item.c3_profile_cache = profile_cache
            allocations.append((cap, item))
            return item
        budget = stage_budget(100000)
        radio = _site_radio
        evidence = _site_survey_evidence(bounds, (lat, lon), datasets, stage_budget(100000), deadline)
        directory, ids, network, profiles, calibration, sampling, calibration_sampling = (
            evidence[k] for k in ('directory','ids','network','profiles','calibration','sampling','calibration_sampling'))
        links = []
        for rec in network['selected_repeaters']:
            key = rec['public_key']
            target = next(r for r in directory if r['public_key']==key)
            link = screen_radio_path((lat,lon),(float(target['lat']),float(target['lon'])),height,10,
                radio_frequency_mhz=869.618,transmitter_radio_profile=radio(gain),receiver_radio_profile=profiles[key],
                required_link_margin_db=0,fresnel_clearance_fraction=.6,network_assumptions_available=True,
                datasets=datasets,budget=budget,deadline=deadline)
            links.append(dict(public_key=key,name=rec['name'],lat=target['lat'],lon=target['lon'],state=link['state'],margin=link.get('minimum_link_margin_db')))
        # Compare heights on a common local grid; wide coverage is a separate coarse pass.
        near = dict(south=max(bounds['south'],lat-5/111.195),north=min(bounds['north'],lat+5/111.195),
                    west=max(bounds['west'],lon-5/111.195/max(.1,math.cos(math.radians(lat)))),
                    east=min(bounds['east'],lon+5/111.195/max(.1,math.cos(math.radians(lat)))))
        cache = {}
        def assess(area, resolution, h, budget, backhaul=None):
            doc = validate_coverage_assessment_request(dict(boundary=area,cell_size_m=resolution,
                active_repeater_ids=ids or None,existing_antenna_height_m=10,existing_radio_profiles=profiles,
                proposed_repeater=dict(coordinates=[lat,lon],antenna_height_m=h,radio_profile=radio(gain)),
                receiver_radio_profile=radio(3),receiver_antenna_height_m=2,radio_frequency_mhz=869.618,
                fresnel_clearance_fraction=.6,required_link_margin_db=0,direction='bidirectional'))
            return run_coverage_assessment(doc,directory_rows=directory,datasets=datasets,terrain_status=status,
                terrain_warning=warning,budget=budget,deadline=deadline,existing_state_cache=cache, manual_backhaul=backhaul, manual_origin=(lat,lon))
        passing = next((x for x in links if x['state']=='pass'), None)
        direct = dict(state='pass' if passing else ('unassessed' if any(x['state']=='unassessed' for x in links) else 'unknown' if not links or any(x['state']=='unknown' for x in links) else 'fail'),
                      preferred_repeater_id=passing['public_key'] if passing else None)
        # Local height comparison retains a separate allocation.
        near_result = None
        wide = None
        comparisons = []
        best = None
        height_budget = stage_budget(200000)
        for h in (v for v in (12,10,8,5,3) if v<=height):
            if height_budget.remaining<=0 or time.monotonic()>=deadline:
                break
            result = assess(near,2000,h,height_budget,direct if h==height else None)
            if h == height:
                near_result = result
            complete = result.get('status')=='available' and result['computation_limits']['status']=='not_reached'
            score = (result.get('definite_modelled_additional_local_area_m2') or 0)+(result.get('signal_improvement_overlap_area_m2') or 0)
            viable = result['candidate_backhaul']['state']=='pass'
            comparisons.append(dict(height=h,complete=complete,improvement_area_m2=score,backhaul=result['candidate_backhaul']['state']))
        eligible = [x for x in comparisons if x['complete'] and x['backhaul']=='pass']
        if len(comparisons)==sum(v<=height for v in (12,10,8,5,3)) and all(x['complete'] for x in comparisons) and eligible:
            peak = max(x['improvement_area_m2'] for x in eligible)
            best = min(x['height'] for x in eligible if x['improvement_area_m2']>=peak*.95)
        if time.monotonic()<deadline:
            wide_budget = stage_budget(800000)
            def extent_at(km):
                dy = km/111.195; dx = dy/max(.1,math.cos(math.radians(lat)))
                return dict(south=max(bounds['south'],lat-dy),north=min(bounds['north'],lat+dy),west=max(bounds['west'],lon-dx),east=min(bounds['east'],lon+dx))
            search = extent_at(60)
            wide = assess(search,24000,height,wide_budget,direct)
            # Expand only on positive outer-band evidence; unknown remains unknown.
            outer = any(c['proposed_local_state']=='pass' and max(abs(c['sample_point']['lat']-lat)*111.195,abs(c['sample_point']['lon']-lon)*111.195*math.cos(math.radians(lat))) >= 36 for c in wide['cells'])
            if outer and search != bounds and wide_budget.remaining >= 100000 and time.monotonic()<deadline:
                expanded = assess(bounds,48000,height,wide_budget,direct)
                if expanded['status']=='available':
                    wide = expanded
                    search = bounds
            bounds = search
        # Coarse cells are screening samples, not displayable coverage areas.
        # Refine passing and near-threshold samples, including distant islands.
        refinements = []
        if wide:
            promising = [c for c in wide['cells'] if c['proposed_local_state']=='pass' or
                         (c.get('proposed_minimum_link_margin_db') is not None and
                          c['proposed_minimum_link_margin_db'] >= 0)]
            promising.sort(key=lambda c: (c['proposed_local_state']!='pass',
                -c['proposed_minimum_link_margin_db']))
            for cell in promising[:8]:
                if wide_budget.remaining < 20000 or time.monotonic() >= deadline:
                    break
                # Use the entire parent envelope, rather than a 12 km square
                # around its centre. Fine samples remain estimates in their own grid.
                coords = [pt for polygon in cell['geometry']['coordinates']
                          for ring in polygon for pt in ring]
                area = dict(south=max(bounds['south'],min(pt[1] for pt in coords)),
                            north=min(bounds['north'],max(pt[1] for pt in coords)),
                            west=max(bounds['west'],min(pt[0] for pt in coords)),
                            east=min(bounds['east'],max(pt[0] for pt in coords)))
                if area['south'] < area['north'] and area['west'] < area['east']:
                    detail = assess(area,6000,height,wide_budget,direct)
                    refinements.append(detail)
        return jsonify(coverage=wide, refinements=refinements, local_coverage=near_result, links=links, heights=comparisons, recommended_height=best,
            assessed_height=height, network=network, calibration=calibration, calibration_sampling=calibration_sampling,
            observation_sampling=sampling, terrain_work_units=sum(cap-item.remaining for cap,item in allocations),
            extent=bounds, extent_note='Wide-area screening samples are points, not coverage polygons. Selective 6 km predictions and local 2 km predictions are shown separately. Unsampled areas remain unknown. Search is bounded by terrain, work and a 120 km safety envelope. Height comparison is local.',
            verified_connectivity=False)
    except (ValueError, TypeError, KeyError) as error:
        return jsonify(error='Site assessment unavailable',detail=str(error)),422
    except Exception:
        app.logger.exception('Manual site assessment failed')
        return jsonify(error='Site assessment unavailable'),503
    finally:
        try:
            resources.close()
        finally:
            try:
                for ds in datasets:
                    ds.close()
            finally:
                _busy.release()

@app.get('/')
def home(): return render_template('index.html')

if __name__ == '__main__': app.run(host='0.0.0.0', port=8080)
