
"""Synchronise UK MeshCore repeaters from the public map API."""

import json
import sqlite3
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from wardriving.protocol import normalize_directory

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


def uk_repeater_directory(document):
    """Validate and retain repeaters within UK geographic bounds."""
    repeaters = normalize_directory(document)
    result = []

    for repeater in repeaters:
        lat = repeater["lat"]
        lon = repeater["lon"]

        if lat is None or lon is None:
            continue

        if not (
            UK_BOUNDS["south"] <= lat <= UK_BOUNDS["north"]
            and UK_BOUNDS["west"] <= lon <= UK_BOUNDS["east"]
        ):
            continue

        result.append(repeater)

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

    return json.loads(payload)


def merge_repeaters(db_path, repeaters):
    """Merge repeater records without deleting existing entries."""
    with sqlite3.connect(db_path, timeout=30) as connection:
        connection.execute("PRAGMA busy_timeout=30000")

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS repeater_sync_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )

        connection.executemany(
            """
            INSERT INTO repeaters (public_key, name, lat, lon)
            VALUES (:public_key, :name, :lat, :lon)
            ON CONFLICT(public_key) DO UPDATE SET
                name = excluded.name,
                lat = COALESCE(excluded.lat, repeaters.lat),
                lon = COALESCE(excluded.lon, repeaters.lon)
            """,
            repeaters,
        )

        timestamp = datetime.now(timezone.utc).isoformat()

        connection.execute(
            """
            INSERT INTO repeater_sync_meta (key, value)
            VALUES ('last_success', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (timestamp,),
        )

        connection.execute(
            """
            INSERT INTO repeater_sync_meta (key, value)
            VALUES ('last_count', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (str(len(repeaters)),),
        )

    return {
        "status": "success",
        "repeaters_received": len(repeaters),
        "last_success": timestamp,
    }


def sync_repeaters(db_path):
    """Download, validate and merge the UK repeater directory."""
    document = download_directory()
    repeaters = uk_repeater_directory(document)
    return merge_repeaters(db_path, repeaters)


if __name__ == "__main__":
    import os

    db_path = Path(os.getenv("DATA_DIR", "/data")) / "wardriver.sqlite"

    if not db_path.exists():
        raise SystemExit(f"Database not found: {db_path}")

    print(json.dumps(sync_repeaters(db_path), indent=2))
