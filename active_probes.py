"""Active wardriving: who answered when a driver asked "which repeaters can hear me?".

The app sends MeshCore's one-hop discovery request, waits for the replies and
uploads the finished result as a probe. Silence proves little on its own:
repeaters can be hidden, busy or on old firmware, and answer only a few
requests every two minutes.
"""
import re
from math import floor, isfinite

MAX_PROBES = 2000
MAX_REPLIES = 64
DEAD_AFTER_UNANSWERED = 3
# The same squares of about 100 m as the Coverage Map (reception-map.js).
CELL_LAT, CELL_LON = .0009, .00145


def ensure_probe_schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS probes(
        session_id TEXT NOT NULL, tag TEXT NOT NULL, ts TEXT,
        lat REAL NOT NULL, lon REAL NOT NULL, accuracy REAL,
        PRIMARY KEY(session_id, tag))''')
    db.execute('''CREATE TABLE IF NOT EXISTS probe_replies(
        session_id TEXT NOT NULL, tag TEXT NOT NULL, key_prefix TEXT NOT NULL,
        uplink_snr REAL NOT NULL, snr REAL, rssi REAL,
        PRIMARY KEY(session_id, tag, key_prefix))''')


def _number(value, low, high, optional=False):
    if value is None and optional:
        return None
    if type(value) not in (int, float) or not isfinite(value) or not low <= value <= high:
        raise ValueError('Invalid probe measurement')
    return float(value)


def _hex(value, length):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{%d}' % length, value):
        raise ValueError('Invalid probe identifier')
    return value


def _items(value, limit, name):
    if not isinstance(value, list) or len(value) > limit or not all(
            isinstance(item, dict) for item in value):
        raise ValueError(f'{name} must be a list of at most {limit} objects')
    return value


def validate_probes(value):
    """Check an upload's optional probes before anything is saved."""
    probes, tags = [], set()
    for item in _items([] if value is None else value, MAX_PROBES, 'probes'):
        tag = _hex(item.get('tag'), 8)
        if tag in tags:
            raise ValueError('Repeated probe')
        tags.add(tag)
        replies = {}
        for reply in _items(item.get('replies'), MAX_REPLIES, 'replies'):
            replies[_hex(reply.get('key_prefix'), 16)] = (
                _number(reply.get('uplink_snr'), -64, 64),
                _number(reply.get('snr'), -64, 64, optional=True),
                _number(reply.get('rssi'), -200, 50, optional=True))
        probes.append({
            'tag': tag, 'ts': str(item.get('timestamp') or '')[:64],
            'lat': _number(item.get('lat'), -90, 90),
            'lon': _number(item.get('lon'), -180, 180),
            'accuracy': _number(item.get('accuracy_m'), 0, 1e6, optional=True),
            'replies': replies})
    return probes


def save_probes(db, session_id, probes):
    db.executemany('INSERT INTO probes VALUES(?,?,?,?,?,?)', [
        (session_id, p['tag'], p['ts'], p['lat'], p['lon'], p['accuracy'])
        for p in probes])
    db.executemany('INSERT INTO probe_replies VALUES(?,?,?,?,?,?)', [
        (session_id, p['tag'], prefix, *measured)
        for p in probes for prefix, measured in p['replies'].items()])


def _cell(lat, lon):
    return floor(lat / CELL_LAT), floor(lon / CELL_LON)


def probe_squares(db, directory, where='1', params=()):
    """Totals for each 100 m square, without times or drives.

    where: which drives and dates to count. It only ever holds fixed text, with
    the values in params, and applies to both checks and packets.
    """
    names = {row['public_key'][:16]: row for row in directory}
    replies = {}
    for sid, tag, prefix, snr in db.execute(
            'SELECT session_id,tag,key_prefix,uplink_snr FROM probe_replies'):
        replies.setdefault((sid, tag), []).append((prefix, snr))
    squares = {}
    for sid, tag, lat, lon in db.execute(
            'SELECT session_id,tag,lat,lon FROM probes WHERE ' + where, params):
        square = squares.setdefault(_cell(lat, lon), {'asked': 0, 'answered': 0, 'uplinks': {}})
        answers = replies.get((sid, tag), ())
        square['asked'] += 1
        square['answered'] += bool(answers)
        for prefix, snr in answers:
            square['uplinks'].setdefault(prefix, []).append(snr)
    if not squares:
        return []
    heard = {_cell(lat, lon) for lat, lon in db.execute(
        "SELECT lat,lon FROM observations WHERE kind='packet' "
        'AND lat IS NOT NULL AND lon IS NOT NULL AND rssi IS NOT NULL AND ' + where, params)}
    result = []
    for cell, square in squares.items():
        if square['answered']:
            status = 'two_way'
        elif cell in heard:
            status = 'heard_only'
        elif square['asked'] >= DEAD_AFTER_UNANSWERED:
            status = 'likely_dead'
        else:
            status = 'no_answer'
        repeaters = [{
            'public_key': names[prefix]['public_key'] if prefix in names else prefix,
            'name': names[prefix]['name'] if prefix in names else prefix[:8].upper(),
            'uplink_snr': round(sum(snrs) / len(snrs), 1),
        } for prefix, snrs in square['uplinks'].items()]
        result.append({
            'lat': round((cell[0] + .5) * CELL_LAT, 6),
            'lon': round((cell[1] + .5) * CELL_LON, 6),
            'asked': square['asked'], 'answered': square['answered'], 'status': status,
            'repeaters': sorted(repeaters, key=lambda r: -r['uplink_snr'])})
    return result
