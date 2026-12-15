"""Create a deterministic, isolated MeshCore wardriving SQLite fixture.

Synthetic observations are NOT real MeshCore transmissions or measured RF.
Never point --output at a production database. Existing outputs are refused.
"""
import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import math

SCHEMA = '''
CREATE TABLE sessions(id TEXT PRIMARY KEY,created_at TEXT NOT NULL,source TEXT,packets INTEGER,track INTEGER);
CREATE TABLE observations(id INTEGER PRIMARY KEY AUTOINCREMENT,session_id TEXT NOT NULL,kind TEXT NOT NULL,ts TEXT,lat REAL,lon REAL,rssi REAL,snr REAL,accuracy REAL,payload_hex TEXT,node_id TEXT,FOREIGN KEY(session_id) REFERENCES sessions(id));
CREATE INDEX obs_session ON observations(session_id);
CREATE INDEX obs_kind ON observations(kind);
CREATE TABLE repeaters(public_key TEXT PRIMARY KEY,name TEXT NOT NULL,lat REAL,lon REAL);
'''

# Three fictional repeaters within the example Swindon-area survey rectangle.
REPEATERS = [
    ('11'*32, 'SYNTHETIC West', 51.567, -1.827),
    ('22'*32, 'SYNTHETIC Central', 51.559, -1.765),
    ('33'*32, 'SYNTHETIC East', 51.568, -1.705),
]

def create(output):
    output = Path(output).expanduser().resolve()
    if output.exists():
        raise FileExistsError(f'Refusing to overwrite existing database: {output}')
    output.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(output)
    try:
        db.executescript(SCHEMA)
        db.executemany('INSERT INTO repeaters VALUES (?,?,?,?)', REPEATERS)
        base = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
        # Each of three passes covers the same east-west corridor. Three zones:
        # strong observed reception, weak observed reception, and track-only
        # (unknown reception, NOT a confirmed coverage gap).
        for session in range(3):
            sid = f'SYNTHETIC-DRIVE-{session+1}'
            start = base + timedelta(days=session)
            tracks = 0
            packets = 0
            for i in range(90):
                fraction = i / 89
                lat = 51.56 + 0.007 * math.sin(fraction * math.pi * 2) + session * 0.00008
                lon = -1.84 + fraction * 0.155
                ts = (start + timedelta(seconds=i*18)).isoformat()
                db.execute('INSERT INTO observations(session_id,kind,ts,lat,lon,accuracy) VALUES (?,?,?,?,?,?)',
                           (sid, 'track', ts, lat, lon, 5.0))
                tracks += 1
                if fraction < 0.35:  # measured strong
                    rssi, snr = -83 - (i % 5), 7.0
                elif fraction < 0.70:  # measured weak
                    rssi, snr = -117 - (i % 4), -8.0
                else:  # track-only, never invent failed packets
                    continue
                # Deliberately omit payload_hex: no fabricated last-hop identity.
                db.execute('INSERT INTO observations(session_id,kind,ts,lat,lon,rssi,snr,accuracy,payload_hex,node_id) VALUES (?,?,?,?,?,?,?,?,?,?)',
                           (sid, 'packet', ts, lat, lon, rssi, snr, 5.0, None, None))
                packets += 1
            db.execute('INSERT INTO sessions(id,created_at,source,packets,track) VALUES (?,?,?,?,?)',
                       (sid, start.isoformat(), 'SYNTHETIC TEST DATA - NOT REAL', packets, tracks))
        db.commit()
        print(f'Created synthetic fixture: {output}')
        for table in ('sessions','observations','repeaters'):
            print(f'{table}: {db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]}')
    except Exception:
        db.close()
        output.unlink(missing_ok=True)
        raise
    finally:
        try: db.close()
        except Exception: pass

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', default='synthetic_wardrive/data/wardriver.sqlite')
    args = parser.parse_args()
    create(args.output)
