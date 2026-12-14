
"""Safety tests for automatic MeshCore repeater synchronisation."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from network.repeater_sync import (
    merge_repeaters,
    sync_repeaters,
    uk_repeater_directory,
)
from wardriving.protocol import build_index, classify


def repeater(key, name, lat=51.5, lon=-1.5):
    return {
        "public_key": key,
        "name": name,
        "lat": lat,
        "lon": lon,
    }


class RepeaterSyncTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "wardriver.sqlite"

        with sqlite3.connect(self.db_path) as db:
            db.executescript("""
                CREATE TABLE repeaters (
                    public_key TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    lat REAL,
                    lon REAL
                );

                CREATE TABLE observations (
                    id INTEGER PRIMARY KEY,
                    payload_hex TEXT
                );
            """)

        self.key_a = "11" * 32
        self.key_b = "22" * 32
        self.key_c = "33" * 32

        merge_repeaters(
            self.db_path,
            [repeater(self.key_a, "Existing repeater")]
        )

    def tearDown(self):
        self.temp.cleanup()

    def count(self):
        with sqlite3.connect(self.db_path) as db:
            return db.execute(
                "SELECT COUNT(*) FROM repeaters"
            ).fetchone()[0]

    def test_duplicate_sync_does_not_duplicate_records(self):
        rows = [repeater(self.key_a, "Existing repeater")]

        merge_repeaters(self.db_path, rows)
        merge_repeaters(self.db_path, rows)

        self.assertEqual(self.count(), 1)

    def test_missing_repeaters_are_preserved(self):
        merge_repeaters(
            self.db_path,
            [repeater(self.key_b, "New repeater")]
        )

        with sqlite3.connect(self.db_path) as db:
            keys = {
                row[0]
                for row in db.execute(
                    "SELECT public_key FROM repeaters"
                )
            }

        self.assertEqual(keys, {self.key_a, self.key_b})

    def test_missing_coordinates_do_not_erase_existing(self):
        merge_repeaters(
            self.db_path,
            [repeater(self.key_a, "Renamed", None, None)]
        )

        with sqlite3.connect(self.db_path) as db:
            row = db.execute(
                """
                SELECT name, lat, lon
                FROM repeaters
                WHERE public_key=?
                """,
                (self.key_a,),
            ).fetchone()

        self.assertEqual(row, ("Renamed", 51.5, -1.5))

    def test_observations_are_unchanged(self):
        with sqlite3.connect(self.db_path) as db:
            db.execute(
                "INSERT INTO observations VALUES (?, ?)",
                (1, "deadbeef"),
            )

        merge_repeaters(
            self.db_path,
            [repeater(self.key_b, "Another repeater")]
        )

        with sqlite3.connect(self.db_path) as db:
            rows = db.execute(
                "SELECT * FROM observations"
            ).fetchall()

        self.assertEqual(rows, [(1, "deadbeef")])

    def test_failed_download_preserves_database(self):
        before = self.count()

        with patch(
            "network.repeater_sync.download_directory",
            side_effect=ConnectionError("Network unavailable"),
        ):
            with self.assertRaises(ConnectionError):
                sync_repeaters(self.db_path)

        self.assertEqual(self.count(), before)

    def test_invalid_directory_preserves_database(self):
        with patch(
            "network.repeater_sync.download_directory",
            return_value={"invalid": "response"},
        ):
            with self.assertRaises(ValueError):
                sync_repeaters(self.db_path)

        self.assertEqual(self.count(), 1)

    def test_outside_uk_is_rejected(self):
        document = [
            {
                "public_key": self.key_b,
                "type": 2,
                "adv_name": "Australian repeater",
                "adv_lat": -33.8,
                "adv_lon": 151.2,
            }
        ]

        with self.assertRaises(ValueError):
            uk_repeater_directory(document)

    def test_hash_collision_is_not_forced_to_one_repeater(self):
        directory = [
            repeater("aa" + "11" * 31, "Repeater A"),
            repeater("aa" + "22" * 31, "Repeater B"),
        ]

        index = build_index(directory)

        # Flood packet with a one-byte path hash of AA.
        packet_hex = "01" + "01" + "aa" + "00"

        result = classify(packet_hex, index)

        self.assertNotEqual(
            result.get("repeater_key"),
            directory[0]["public_key"],
        )
        self.assertNotEqual(
            result.get("repeater_key"),
            directory[1]["public_key"],
        )


if __name__ == "__main__":
    unittest.main()
