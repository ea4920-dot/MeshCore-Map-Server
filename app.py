import os, json, sqlite3, hmac, math
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from flask import Flask, request, jsonify, render_template, Response
from werkzeug.exceptions import RequestEntityTooLarge
from coverage import (
    MAX_PACKET_HEX_TEXT_SIZE,
    build_index,
    classify,
    diagnose_route,
    normalize_directory,
)
from repeater_sync import SOURCE_URL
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

MAX_V2_DIRECTORY = 10000
DEFAULT_V2_SCAN = 1000
MAX_V2_SCAN = 5000
MAX_V2_SESSION_LENGTH = 256
MAX_DECODER_DIAGNOSTIC_LIMIT = 100

DATA = Path(os.getenv('DATA_DIR', '/data'))
DATA.mkdir(parents=True, exist_ok=True)
DB = DATA / 'wardriver.sqlite'
TOKEN = os.getenv('UPLOAD_TOKEN', '')
ORIGIN = os.getenv('ALLOWED_ORIGIN', 'https://ea4920-dot.github.io')
app = Flask(__name__)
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
init()

@app.after_request
def cors(resp):
    if request.headers.get('Origin') == ORIGIN:
        resp.headers['Access-Control-Allow-Origin'] = ORIGIN
        resp.headers['Vary'] = 'Origin'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization'
        resp.headers['Access-Control-Allow-Methods'] = 'POST, OPTIONS, GET'
    return resp

def authorized():
    supplied = request.headers.get('Authorization', '').removeprefix('Bearer ').strip()
    return bool(TOKEN) and hmac.compare_digest(supplied, TOKEN)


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

@app.get('/health')
def health(): return jsonify(status='ok')


@app.post('/api/terrain/upload')
def upload_terrain():
    if not TOKEN:
        return jsonify(error='Server upload token not configured'), 503
    if not authorized():
        return jsonify(error='Unauthorized'), 401
    if request.mimetype != 'application/octet-stream':
        return jsonify(error='Content-Type must be application/octet-stream'), 415
    if MAX_DEM_UPLOAD_BYTES <= 0:
        return jsonify(error='DEM uploads are disabled by server configuration'), 503

    request.max_content_length = MAX_DEM_UPLOAD_BYTES
    directory = dem_directory()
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
        os.replace(temporary_path, destination)
        temporary_path = None
        metadata.update(filename=DEM_FILENAME, size_bytes=size)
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
    for path in files[:16]:
        try:
            metadata = inspect_dem_file(path)
            size = path.stat().st_size
        except (OSError, ValueError):
            continue
        return jsonify(
            available=True,
            filename=path.name,
            size_bytes=size,
            crs=metadata['crs'],
            resolution=metadata['resolution'],
            bounds=metadata['bounds'],
        )
    return jsonify(available=False, filename=None)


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
    with connect() as c:
        if c.execute('SELECT id FROM sessions WHERE id=?', (sid,)).fetchone():
            return jsonify(status='already_exists', session_id=sid), 200
        c.execute('INSERT INTO sessions VALUES(?,?,?,?,?)', (sid, datetime.now(timezone.utc).isoformat(), str(obj.get('source', 'WarDriver'))[:100], len(packets), len(track)))
        c.executemany('INSERT INTO observations(session_id,kind,ts,lat,lon,rssi,snr,accuracy,payload_hex,node_id) VALUES(?,?,?,?,?,?,?,?,?,?)', rows)
    return jsonify(status='saved', session_id=sid, packets=len(packets), track=len(track)), 201

@app.get('/api/sessions')
def sessions():
    with connect() as c:
        rows = c.execute('SELECT * FROM sessions ORDER BY created_at DESC LIMIT 500').fetchall()
    return jsonify([dict(row) for row in rows])

@app.get('/api/observations')
def observations():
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


@app.get('/api/repeaters/directory')
def repeater_directory():
    """Read-only directory for WarDriver clients."""
    with connect() as c:
        rows = c.execute(
            """
            SELECT public_key, name, lat, lon
            FROM repeaters
            ORDER BY name, public_key
            """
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
    })


@app.get('/api/repeaters/sync-status')
def repeater_sync_status():
    """Return the most recent successful directory refresh."""
    with connect() as c:
        table_exists = c.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type = 'table' AND name = 'repeater_sync_meta'
            """
        ).fetchone()

        metadata = {}
        if table_exists:
            metadata = dict(c.execute(
                "SELECT key, value FROM repeater_sync_meta"
            ).fetchall())

        total = c.execute(
            "SELECT COUNT(*) FROM repeaters"
        ).fetchone()[0]

    return jsonify({
        "source": SOURCE_URL,
        "last_success": metadata.get("last_success"),
        "last_count": int(metadata.get("last_count", 0)),
        "stored_repeaters": total,
    })


@app.get('/api/coverage')
def coverage():
    sid = request.args.get('session', '')
    limit = min(max(int(request.args.get('limit', '50000')), 1), 100000)
    with connect() as c:
        directory = [dict(r) for r in c.execute('SELECT * FROM repeaters')]
        index = build_index(directory)
        where = "kind='packet' AND lat IS NOT NULL AND lon IS NOT NULL AND rssi IS NOT NULL"
        params = []
        if sid:
            where += ' AND session_id=?'
            params.append(sid)
        rows = c.execute('SELECT id,session_id,ts,lat,lon,rssi,snr,accuracy,payload_hex FROM observations WHERE ' + where + ' ORDER BY id DESC LIMIT ?', (*params, limit)).fetchall()
    points = []
    counts = {}
    for row in rows:
        evidence = classify(row['payload_hex'], index)
        key = evidence['repeater_key']
        if key:
            counts[key] = counts.get(key, 0) + 1
        points.append({'lat':row['lat'],'lon':row['lon'],'rssi':row['rssi'],'snr':row['snr'],'ts':row['ts'], 'session':row['session_id'], 'evidence':evidence['evidence'],'repeater_key':key,'hash_width':evidence['width']})
    heard = [{**r, 'likely_count': counts[r['public_key']]} for r in directory if counts.get(r['public_key'])]
    heard.sort(key=lambda r:(r['name'].casefold(),r['public_key']))
    return jsonify(points=points, heard_repeaters=heard, total_receptions=len(rows), shown=len(points), capped=len(rows)==limit, directory_count=len(directory))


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
    try:
        plan_request = validate_plan_request(request.get_json(silent=True))
    except PlanningLimitError as error:
        return jsonify(error='Planning limit exceeded', detail=str(error)), 413
    except ValueError as error:
        return jsonify(error='Invalid planning request', detail=str(error)), 400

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
                     FROM observations ORDER BY id DESC LIMIT ?)
               ORDER BY id ASC''',
            (MAX_PLANNING_ROWS + 1,),
        ).fetchall()
        if plan_request["include_connectivity"]:
            connectivity_observation_rows = connection.execute(
                '''SELECT id,kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id
                   FROM (
                       SELECT id,kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id
                       FROM observations
                       WHERE kind='packet'
                       ORDER BY id DESC
                       LIMIT ?
                   )
                   ORDER BY id ASC''',
                (MAX_CONNECTIVITY_DIAGNOSTIC_OBSERVATIONS + 1,),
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
    result['observation_scan_capped'] = scan_capped
    if scan_capped:
        result['evidence_warnings'] = [
            f"Only the most recent {MAX_PLANNING_ROWS} observations were considered."
        ]
    else:
        result['evidence_warnings'] = []
    return jsonify(result)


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

@app.get('/')
def home(): return render_template('index.html')

if __name__ == '__main__': app.run(host='0.0.0.0', port=8080)
