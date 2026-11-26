import os, json, sqlite3, hmac, math
from datetime import datetime, timezone
from pathlib import Path
from flask import Flask, request, jsonify, render_template, Response
from coverage import build_index, classify, normalize_directory

DATA = Path(os.getenv('DATA_DIR', '/data'))
DATA.mkdir(parents=True, exist_ok=True)
DB = DATA / 'wardriver.sqlite'
TOKEN = os.getenv('UPLOAD_TOKEN', '')
ORIGIN = os.getenv('ALLOWED_ORIGIN', 'https://ea4920-dot.github.io')
app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = int(os.getenv('MAX_UPLOAD_BYTES', '10485760'))

def connect():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA journal_mode=WAL')
    return c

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

def number(value, minimum=None, maximum=None):
    if value is None: return None
    v = float(value)
    if not math.isfinite(v) or (minimum is not None and v < minimum) or (maximum is not None and v > maximum):
        raise ValueError('Invalid measurement')
    return v

@app.get('/health')
def health(): return jsonify(status='ok')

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
            payload = str(item.get('payload_hex') or '')[:1024] if kind == 'packet' else None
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

@app.get('/')
def home(): return render_template('index.html')

if __name__ == '__main__': app.run(host='0.0.0.0', port=8080)
