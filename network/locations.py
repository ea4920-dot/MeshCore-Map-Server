"""D2-dev.2: user-confirmed repeater positions, separate from directory data.

No RF transmissions. Confirmation is not direct-reception or link verification.
The location register is not used for RF calculations in this release.
"""
from datetime import datetime, timezone
import math
import re

_KEY = re.compile(r"^[0-9a-f]{64}$")


def ensure_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS d2_confirmed_locations (
        public_key TEXT PRIMARY KEY,
        lat REAL NOT NULL, lon REAL NOT NULL,
        height_min_m REAL NOT NULL, height_max_m REAL NOT NULL,
        confirmed_at TEXT NOT NULL, updated_at TEXT NOT NULL
    )""")


def validate_key(value):
    if not isinstance(value, str) or not _KEY.fullmatch(value):
        raise ValueError('Invalid repeater public_key (64 lowercase hex characters required)')
    return value


def validate_confirmation(obj):
    if not isinstance(obj, dict) or set(obj) != {
            'public_key', 'lat', 'lon', 'height_min_m', 'height_max_m'}:
        raise ValueError('Expected public_key, lat, lon, height_min_m and height_max_m')
    key = validate_key(obj['public_key'])
    numbers = {}
    for field, low, high in (('lat', -90, 90), ('lon', -180, 180),
                             ('height_min_m', 0, 100), ('height_max_m', 0, 100)):
        value = obj[field]
        if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError('Invalid ' + field)
        numbers[field] = float(value)
    if numbers['height_min_m'] > numbers['height_max_m']:
        raise ValueError('height_min_m cannot exceed height_max_m')
    return {'public_key': key, **numbers}


def list_confirmations(db):
    return {row[0]: {'lat': row[1], 'lon': row[2], 'height_min_m': row[3],
                     'height_max_m': row[4], 'confirmed_at': row[5],
                     'updated_at': row[6]}
            for row in db.execute("""SELECT public_key,lat,lon,height_min_m,height_max_m,
                                    confirmed_at,updated_at FROM d2_confirmed_locations""")}


def save_confirmation(db, location):
    now = datetime.now(timezone.utc).isoformat()
    db.execute("""INSERT INTO d2_confirmed_locations
                  (public_key,lat,lon,height_min_m,height_max_m,confirmed_at,updated_at)
                  VALUES (?,?,?,?,?,?,?)
                  ON CONFLICT(public_key) DO UPDATE SET
                    lat=excluded.lat, lon=excluded.lon,
                    height_min_m=excluded.height_min_m,
                    height_max_m=excluded.height_max_m,
                    updated_at=excluded.updated_at""",
               (location['public_key'], location['lat'], location['lon'],
                location['height_min_m'], location['height_max_m'], now, now))


def withdraw_confirmation(db, public_key):
    validate_key(public_key)
    return db.execute('DELETE FROM d2_confirmed_locations WHERE public_key=?',
                      (public_key,)).rowcount > 0
