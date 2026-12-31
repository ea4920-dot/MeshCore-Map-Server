
"""Keep the repeater directory up to date from two public sources.

- The whole UK list, from the MeshCore map. It is a very large download, so it is
  fetched a few times a day.
- The repeaters kingnode's own radio is hearing, fetched every minute. A repeater
  heard on the air is fresher than the MeshCore map, so its name and position win.
"""

import gzip
import json
import math
import os
import sqlite3
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from coverage import normalize_directory

SOURCE_URL = "https://map.meshcore.dev/api/v1/nodes?binary=0"

# Broad UK geographic bounds, including Northern Ireland.
UK_BOUNDS = {
    "south": 49.5,
    "north": 59.5,
    "west": -8.7,
    "east": 2.1,
}

MIN_REPEATERS = 100
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024

# Empty turns the live source off.
LIVE_SOURCE_URL = os.getenv("LIVE_REPEATER_URL", "https://kingnode.uk/api/mesh.json")
LIVE_MAX_BYTES = 10 * 1024 * 1024
LIVE_MAX_AGE_SECONDS = 7 * 24 * 60 * 60

# The full list keeps repeaters long after they go quiet.
LISTED_MAX_AGE_SECONDS = 30 * 24 * 60 * 60

# About 10 m. Smaller moves are GPS jitter or rounding, not a moved repeater.
MOVED_DEGREES = 0.0001


# Far enough that it is somewhere else, not the same mast with a tidied-up position.
RELOCATED_KM = 0.3


def utc_now():
    return datetime.now(timezone.utc)


def in_uk(lat, lon):
    return (
        lat is not None and lon is not None
        and UK_BOUNDS["south"] <= lat <= UK_BOUNDS["north"]
        and UK_BOUNDS["west"] <= lon <= UK_BOUNDS["east"]
    )


def uk_repeater_directory(document):
    """Validate and retain repeaters within UK geographic bounds."""
    repeaters = normalize_directory(document)
    result = [r for r in repeaters if in_uk(r["lat"], r["lon"])]

    if len(result) < MIN_REPEATERS:
        raise ValueError(
            f"Suspiciously small UK directory: {len(result)} repeaters"
        )

    return result


def download_directory():
    """Download the public MeshCore node directory."""
    request = urllib.request.Request(
        SOURCE_URL,
        headers={
            "User-Agent": "MeshCore-Map-Server/0.5",
            "Accept": "application/json",
        },
    )

    with urllib.request.urlopen(request, timeout=60) as response:
        content_length = response.headers.get("Content-Length")
        if content_length and int(content_length) > MAX_DOWNLOAD_BYTES:
            raise ValueError("Directory download exceeds size limit")

        payload = response.read(MAX_DOWNLOAD_BYTES + 1)

    if len(payload) > MAX_DOWNLOAD_BYTES:
        raise ValueError("Directory download exceeds size limit")

    # Most entries are not repeaters: dropping them while reading keeps memory low.
    return json.loads(payload, object_hook=_only_repeaters)


def _only_repeaters(entry):
    if "public_key" in entry and str(entry.get("type")) != "2":
        return None
    return entry


def live_repeaters(document, now=None):
    """Repeaters kingnode's radio has heard recently, from its mesh page data."""
    nodes = document.get("nodes") if isinstance(document, dict) else None
    if not isinstance(nodes, list):
        raise ValueError("Expected a list of heard nodes")

    oldest_ms = ((time.time() if now is None else now) - LIVE_MAX_AGE_SECONDS) * 1000
    recent = [
        node for node in nodes
        if isinstance(node, dict)
        and isinstance(node.get("updated_at"), (int, float))
        and node["updated_at"] >= oldest_ms
        # Without a name it would overwrite a known one with "Unnamed repeater".
        and str(node.get("name") or "").strip()
    ]
    result = normalize_directory(recent)
    for repeater in result:
        if not in_uk(repeater["lat"], repeater["lon"]):
            # A wrong position must not replace a good one we already have.
            repeater["lat"] = repeater["lon"] = None
    return result


def download_live():
    request = urllib.request.Request(
        LIVE_SOURCE_URL,
        headers={
            "User-Agent": "MeshCore-Map-Server/0.9",
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
        },
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        stream = response
        if response.headers.get("Content-Encoding") == "gzip":
            stream = gzip.GzipFile(fileobj=response)
        payload = stream.read(LIVE_MAX_BYTES + 1)
    if len(payload) > LIVE_MAX_BYTES:
        raise ValueError("Live repeater list exceeds size limit")
    return json.loads(payload)


def ensure_sync_tables(connection):
    """Create the sync details and the log of which repeaters changed.

    Each repeater has at most one row in the log, holding its latest revision, so a
    phone can ask for everything after the last revision it saw. The triggers cover
    every way a repeater can change, including an administrator's import.
    """
    row_changed = """
        DELETE FROM repeater_changes WHERE public_key = NEW.public_key;
        INSERT INTO repeater_changes (public_key) VALUES (NEW.public_key);
    """
    connection.executescript(
        f"""
        CREATE TABLE IF NOT EXISTS repeater_sync_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS repeater_changes (
            revision INTEGER PRIMARY KEY AUTOINCREMENT,
            public_key TEXT NOT NULL UNIQUE
        );
        CREATE TRIGGER IF NOT EXISTS repeater_added AFTER INSERT ON repeaters
        BEGIN {row_changed} END;
        CREATE TRIGGER IF NOT EXISTS repeater_edited AFTER UPDATE ON repeaters
        WHEN OLD.name IS NOT NEW.name OR OLD.lat IS NOT NEW.lat OR OLD.lon IS NOT NEW.lon
        BEGIN {row_changed} END;
        CREATE TABLE IF NOT EXISTS repeaters_working (
            source TEXT NOT NULL,
            public_key TEXT NOT NULL,
            PRIMARY KEY (source, public_key)
        ) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS repeaters_since (
            public_key TEXT PRIMARY KEY,
            since REAL NOT NULL
        ) WITHOUT ROWID;
        """
    )


@dataclass(frozen=True)
class Working:
    """Public keys of the repeaters that still exist, by who says so."""
    listed: frozenset
    heard: frozenset

    @property
    def all(self):
        return self.listed | self.heard


def working_repeaters(connection):
    """Repeaters in the latest copy of either source, or None if that isn't known yet.

    The repeaters table keeps everything it has ever been given, so old surveys can
    still be read. Planning must not treat a repeater that has gone as one that exists.
    """
    try:
        rows = connection.execute("SELECT source, public_key FROM repeaters_working").fetchall()
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error):
            raise
        return None
    listed = frozenset(key for source, key in rows if source == "listed")
    heard = frozenset(key for source, key in rows if source == "heard")
    return Working(listed, heard) if listed else None


def repeaters_since(connection):
    """When each repeater arrived where it is now, as a timestamp, where that is known."""
    try:
        return dict(connection.execute("SELECT public_key, since FROM repeaters_since"))
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error):
            raise
        return {}


def _record_arrivals(connection, repeaters, added):
    """Note new and moved repeaters. Call before the repeaters table is updated."""
    now = utc_now().timestamp()
    before = {key: (lat, lon) for key, lat, lon in connection.execute(
        "SELECT public_key, lat, lon FROM repeaters")}
    # On the first full list every repeater looks new, though most have been there for years.
    settled = connection.execute(
        "SELECT 1 FROM repeaters_working WHERE source = 'listed' LIMIT 1").fetchone()
    arrivals = {}
    for repeater in repeaters:
        key, lat, lon = repeater["public_key"], repeater["lat"], repeater["lon"]
        if key not in before:
            if settled:
                arrivals[key] = now
            continue
        old_lat, old_lon = before[key]
        if None in (lat, lon, old_lat, old_lon):
            continue
        if math.hypot((lat - old_lat) * 111.195,
                      (lon - old_lon) * 111.195 * math.cos(math.radians(lat))) > RELOCATED_KM:
            arrivals[key] = now
    # The list's date only fills a gap: it doesn't change after a move, and being
    # listed again doesn't make a repeater new.
    connection.executemany(
        "INSERT INTO repeaters_since (public_key, since) VALUES (?, ?) ON CONFLICT DO NOTHING",
        list(added.items()))
    connection.executemany(
        "INSERT OR REPLACE INTO repeaters_since (public_key, since) VALUES (?, ?)",
        [(key, when) for key, when in arrivals.items() if key in before or key not in added])


def _replace_working(connection, source, keys):
    """Make this source's list exactly these keys, writing only what changed."""
    before = {row[0] for row in connection.execute(
        "SELECT public_key FROM repeaters_working WHERE source = ?", (source,))}
    keys = set(keys)
    connection.executemany("DELETE FROM repeaters_working WHERE source = ? AND public_key = ?",
                           [(source, key) for key in before - keys])
    connection.executemany("INSERT INTO repeaters_working (source, public_key) VALUES (?, ?)",
                           [(source, key) for key in keys - before])


def latest_revision(connection):
    return connection.execute(
        "SELECT COALESCE(MAX(revision), 0) FROM repeater_changes"
    ).fetchone()[0]


def _store(db_path, repeaters, details, source, working, added=()):
    """Add or update repeaters, never deleting any, and save the sync details."""
    with sqlite3.connect(db_path, timeout=30) as connection:
        connection.execute("PRAGMA busy_timeout=30000")
        ensure_sync_tables(connection)
        _record_arrivals(connection, repeaters, dict(added))

        connection.executemany(
            f"""
            INSERT INTO repeaters (public_key, name, lat, lon)
            VALUES (:public_key, :name, :lat, :lon)
            ON CONFLICT(public_key) DO UPDATE SET
                name = excluded.name,
                lat = COALESCE(excluded.lat, repeaters.lat),
                lon = COALESCE(excluded.lon, repeaters.lon)
            WHERE excluded.name IS NOT repeaters.name
               OR (excluded.lat IS NOT NULL AND (
                   repeaters.lat IS NULL
                   OR ABS(excluded.lat - repeaters.lat) > {MOVED_DEGREES}))
               OR (excluded.lon IS NOT NULL AND (
                   repeaters.lon IS NULL
                   OR ABS(excluded.lon - repeaters.lon) > {MOVED_DEGREES}))
            """,
            repeaters,
        )
        connection.executemany(
            """
            INSERT INTO repeater_sync_meta (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            [(key, str(value)) for key, value in details.items()],
        )
        _replace_working(connection, source, working)


def quiet_keys(document, now=None):
    """Listed repeaters that nobody has reported hearing for a month."""
    entries = document.get("discovered_contacts") if isinstance(document, dict) else document
    oldest = (time.time() if now is None else now) - LISTED_MAX_AGE_SECONDS
    quiet = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            updated = datetime.fromisoformat(entry["updated_date"].replace("Z", "+00:00")).timestamp()
        except (KeyError, AttributeError, ValueError):
            continue
        if updated < oldest:
            quiet.add(str(entry.get("public_key", "")).lower())
    return quiet


def added_dates(document):
    """When the full list says each repeater was added, as timestamps."""
    entries = document.get("discovered_contacts") if isinstance(document, dict) else document
    dates = {}
    for entry in entries:
        if isinstance(entry, dict):
            try:
                dates[str(entry["public_key"]).lower()] = datetime.fromisoformat(
                    entry["inserted_date"].replace("Z", "+00:00")).timestamp()
            except (KeyError, AttributeError, ValueError):
                continue
    return dates


def merge_repeaters(db_path, repeaters, live=(), quiet=(), added=None):
    """Merge the full list. Repeaters heard live keep their live name and position."""
    merged = {r["public_key"]: r for r in repeaters}
    for heard in live:
        listed = merged.get(heard["public_key"])
        if listed:
            placed = heard if heard["lat"] is not None else listed
            merged[heard["public_key"]] = {
                **heard, "lat": placed["lat"], "lon": placed["lon"],
            }

    timestamp = datetime.now(timezone.utc).isoformat()
    _store(db_path, list(merged.values()),
           {"last_success": timestamp, "last_count": len(repeaters)},
           "listed", {r["public_key"] for r in repeaters} - set(quiet),
           {r["public_key"]: added[r["public_key"]] for r in repeaters if r["public_key"] in added} if added else ())
    return {
        "status": "success",
        "repeaters_received": len(repeaters),
        "last_success": timestamp,
    }


def sync_repeaters(db_path, live=()):
    """Download, validate and merge the UK repeater directory."""
    document = download_directory()
    repeaters = uk_repeater_directory(document)
    return merge_repeaters(db_path, repeaters, live, quiet_keys(document), added_dates(document))


def sync_live(db_path):
    """Merge the repeaters kingnode is hearing now, and return them."""
    repeaters = live_repeaters(download_live())
    _store(db_path, repeaters, {
        "live_last_success": datetime.now(timezone.utc).isoformat(),
        "live_last_count": len(repeaters),
    }, "heard", {r["public_key"] for r in repeaters})
    return repeaters


if __name__ == "__main__":
    db_path = Path(os.getenv("DATA_DIR", "/data")) / "wardriver.sqlite"

    if not db_path.exists():
        raise SystemExit(f"Database not found: {db_path}")

    print(json.dumps(sync_repeaters(db_path), indent=2))
