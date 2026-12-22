import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_initial_data = tempfile.TemporaryDirectory(prefix="meshcore-lab-import-")
os.environ["DATA_DIR"] = _initial_data.name

import app as server
from location_lab import (
    MAX_ESTIMATE_OBSERVATIONS,
    EstimationTimeout,
    InsufficientEvidence,
    attribute_receptions,
    diagnose_observations,
    distance_km,
    estimate_location,
)


REPEATER_KEY = "aa" + "11" * 31
SECOND_REPEATER_KEY = "aa" + "22" * 31
TARGET = (37.5, -122.2)


def route_payload(prefix="aa"):
    width = len(prefix) // 2
    encoded = ((width - 1) << 6) | 1
    return (
        b"\x00"
        + b"\x00" * 4
        + bytes([encoded])
        + bytes.fromhex(prefix)
        + b"\x00"
    ).hex()


def synthetic_observations(target=TARGET, sessions=("session-a", "session-b")):
    offsets = [
        (-0.020, -0.020), (-0.020, 0), (-0.020, 0.020),
        (0, -0.020), (0, 0.020),
        (0.020, -0.020), (0.020, 0), (0.020, 0.020),
    ]
    rows = []
    for session_index, session_id in enumerate(sessions):
        for index, (dlat, dlon) in enumerate(offsets):
            lat, lon = target[0] + dlat, target[1] + dlon
            distance = max(0.1, distance_km(lat, lon, target[0], target[1]))
            rssi = -80 - 20 * math.log10(distance) + session_index * 3
            rows.append({
                "kind": "packet",
                "ts": f"{session_id}-{index}",
                "lat": lat,
                "lon": lon,
                "rssi": rssi,
                "payload_hex": route_payload(),
                "node_id": f"node-{session_index}",
                "session_id": session_id,
            })
    return rows


class LocationLabTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="meshcore-lab-test-")
        server.DB = Path(self.temp.name) / "wardriver.sqlite"
        server.TOKEN = "test-token"
        server.init()
        self.client = server.app.test_client()

    def tearDown(self):
        self.temp.cleanup()

    def import_repeaters(self, repeaters=None):
        if repeaters is None:
            repeaters = [{
                "type": 2, "public_key": REPEATER_KEY, "name": "Synthetic repeater",
                "latitude": TARGET[0], "longitude": TARGET[1],
            }]
        response = self.client.post(
            "/api/repeaters/import",
            headers={"Authorization": "Bearer test-token"},
            json={"discovered_contacts": repeaters},
        )
        self.assertEqual(response.status_code, 200, response.get_json())

    def insert_observations(self, rows):
        with server.connect() as connection:
            for session_id in sorted({row["session_id"] for row in rows}):
                connection.execute(
                    "INSERT INTO sessions(id,created_at,source,packets,track) VALUES(?,?,?,?,?)",
                    (session_id, "2026-01-01T00:00:00+00:00", "synthetic", 0, 0),
                )
            connection.executemany(
                """INSERT INTO observations
                   (kind,ts,lat,lon,rssi,payload_hex,node_id,session_id)
                   VALUES(:kind,:ts,:lat,:lon,:rssi,:payload_hex,:node_id,:session_id)""",
                rows,
            )

    def test_existing_server_api_compatibility_and_schema(self):
        self.import_repeaters()
        tables_before = self.client.get("/api/coverage").get_json()
        self.assertIn("points", tables_before)
        self.assertIn("heard_repeaters", tables_before)
        self.assertEqual(self.client.get("/health").get_json(), {"status": "ok"})
        self.assertEqual(self.client.get("/api/sessions").status_code, 200)
        with mock.patch.object(server, "TOKEN", "test-token"):
            self.assertEqual(self.client.get(
                "/api/observations", headers={"Authorization": "Bearer test-token"}
            ).status_code, 200)
        with server.connect() as connection:
            before = {row["name"]: [col["name"] for col in connection.execute(f"PRAGMA table_info({row['name']})")]
                      for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        server.init()
        with server.connect() as connection:
            after = {row["name"]: [col["name"] for col in connection.execute(f"PRAGMA table_info({row['name']})")]
                     for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(after, before)

        server.TOKEN = "test-token"
        packet_hex = route_payload()
        war_driver_payload = " ".join(
            packet_hex[index:index + 2]
            for index in range(0, len(packet_hex), 2)
        )
        upload = self.client.post("/api/sessions", headers={"Authorization": "Bearer test-token"}, json={
            "session_id": "upload-compat",
            "packets": [{"lat": 37.5, "lon": -122.2, "rssi": -90, "payload_hex": war_driver_payload}],
            "track": [],
        })
        self.assertEqual(upload.status_code, 201)
        self.assertEqual(upload.get_json()["status"], "saved")
        with server.connect() as connection:
            stored_payload = connection.execute(
                "SELECT payload_hex FROM observations WHERE session_id=?",
                ("upload-compat",),
            ).fetchone()["payload_hex"]
        self.assertEqual(stored_payload, war_driver_payload)
        coverage = self.client.get("/api/coverage").get_json()
        self.assertEqual(coverage["heard_repeaters"][0]["likely_count"], 1)

    def test_upload_rejects_oversized_payload_hex_without_truncating_or_storing(self):
        response = self.client.post(
            "/api/sessions",
            headers={"Authorization": "Bearer test-token"},
            json={
                "session_id": "oversized-upload",
                "packets": [{
                    "lat": 37.5,
                    "lon": -122.2,
                    "rssi": -90,
                    "payload_hex": "01" * 513,
                }],
                "track": [],
            },
        )

        self.assertEqual(response.status_code, 413)
        with server.connect() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
                0,
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM observations").fetchone()[0],
                0,
            )

    def test_repeaters_api_omits_known_coordinates_and_reports_evidence_counts(self):
        self.import_repeaters()
        self.insert_observations(synthetic_observations())
        response = self.client.get("/api/lab/repeaters")
        result = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(result["repeaters"]), 1)
        repeater = result["repeaters"][0]
        self.assertEqual(repeater["observation_count"], 16)
        self.assertEqual(repeater["distinct_location_count"], 8)
        self.assertEqual(repeater["session_count"], 2)
        self.assertNotIn("lat", repeater)
        self.assertNotIn("lon", repeater)

    def test_lab_repeaters_filters_by_attributed_count_and_sorts(self):
        alpha_key = "bb" + "22" * 31
        repeaters = [
            {"type": 2, "public_key": REPEATER_KEY, "name": "Zulu", "latitude": TARGET[0], "longitude": TARGET[1]},
            {"type": 2, "public_key": alpha_key, "name": "Alpha", "latitude": None, "longitude": None},
            {"type": 2, "public_key": "cc" + "33" * 31, "name": "Beta", "latitude": TARGET[0], "longitude": TARGET[1]},
            {"type": 2, "public_key": "dd" + "44" * 31, "name": "Unheard", "latitude": TARGET[0], "longitude": TARGET[1]},
        ]
        self.import_repeaters(repeaters)
        rows = []
        for key, name, count in (
            (REPEATER_KEY, "Zulu", 8),
            (alpha_key, "Alpha", 5),
            ("cc" + "33" * 31, "Beta", 5),
        ):
            for index in range(count):
                rows.append({
                    "kind": "packet",
                    "ts": f"{name}-{index}",
                    "lat": TARGET[0] + index * 0.001,
                    "lon": TARGET[1] + index * 0.001,
                    "rssi": -90 - index,
                    "payload_hex": route_payload(key[:2]),
                    "node_id": name,
                    "session_id": f"{name}-session",
                })
        rows.append({
            "kind": "packet", "ts": "unmatched", "lat": TARGET[0], "lon": TARGET[1],
            "rssi": -80, "payload_hex": route_payload("ee"), "node_id": "unmatched",
            "session_id": "unmatched-session",
        })
        self.insert_observations(rows)

        result = self.client.get("/api/lab/repeaters").get_json()
        self.assertEqual(
            [(item["name"], item["observation_count"]) for item in result["repeaters"]],
            [("Zulu", 8), ("Alpha", 5), ("Beta", 5)],
        )
        self.assertNotIn("Unheard", [item["name"] for item in result["repeaters"]])
        self.assertNotIn("lat", result["repeaters"][1])
        self.assertEqual(result["empty_message"], None)

    def test_lab_repeaters_empty_data_message(self):
        result = self.client.get("/api/lab/repeaters").get_json()
        self.assertEqual(result["repeaters"], [])
        self.assertEqual(result["empty_message"], "No repeaters with reception evidence")
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn("Repeater Planner", html)
        self.assertNotIn("Location Lab", html)

    def test_selected_reception_points_remain_available_when_estimate_fails(self):
        self.import_repeaters()
        rows = synthetic_observations()
        for row in rows:
            index = int(row["ts"].rsplit("-", 1)[1])
            row["lat"] = TARGET[0] + (index - 3.5) * 0.012
            row["lon"] = TARGET[1]
        self.insert_observations(rows)

        selected = self.client.get(f"/api/lab/repeaters/{REPEATER_KEY}/receptions")
        selected_data = selected.get_json()
        self.assertEqual(selected.status_code, 200)
        self.assertEqual(len(selected_data["receptions"]), 16)
        self.assertEqual(len({(p["lat"], p["lon"]) for p in selected_data["receptions"]}), 8)

        failed = self.client.post("/api/lab/estimate", json={"repeater_key": REPEATER_KEY})
        failed_data = failed.get_json()
        self.assertEqual(failed.status_code, 422)
        self.assertEqual(len(failed_data["receptions"]), 16)
        self.assertIn("two_dimensional_geometry", failed_data["failed_thresholds"])
        self.assertNotIn("estimated_location", failed_data)
        template = self.client.get("/").get_data(as_text=True)
        self.assertIn('id="planButton"', template)
        self.assertIn('src="/static/js/repeater-planner.js?v=', template)
        planner_js = self.client.get('/static/js/repeater-planner.js').get_data(as_text=True)
        self.assertIn("fetch('/api/lab/plan/c3'", planner_js)
        self.assertIn("Partial wardriving sample; unsampled areas are unknown.", planner_js)

    def test_evidence_filtering_excludes_missing_gps_rssi_and_ambiguous_routes(self):
        directory = [
            {"public_key": REPEATER_KEY, "name": "A"},
            {"public_key": SECOND_REPEATER_KEY, "name": "B"},
        ]
        base = synthetic_observations(sessions=("one",))
        invalid = [
            {**base[0], "ts": "missing-gps", "lat": None},
            {**base[1], "ts": "missing-rssi", "rssi": None},
            {**base[2], "ts": "bad-gps", "lon": 181},
        ]
        ambiguous = {**base[3], "ts": "ambiguous", "payload_hex": route_payload()}
        attributed, _, diagnostics = attribute_receptions(base + invalid + [ambiguous], directory)
        self.assertEqual(len(attributed[REPEATER_KEY]), 0)
        self.assertEqual(diagnostics["ambiguous_route_hash"], len(base) + 1)
        self.assertEqual(diagnostics["invalid_gps"], 2)
        self.assertEqual(diagnostics["invalid_rssi"], 1)

    def test_duplicate_receptions_are_deduplicated(self):
        rows = synthetic_observations(sessions=("one",))
        duplicated = [*rows, dict(rows[0])]
        attributed, stats, diagnostics = attribute_receptions(
            duplicated, [{"public_key": REPEATER_KEY, "name": "A"}]
        )
        self.assertEqual(len(attributed[REPEATER_KEY]), len(rows))
        self.assertEqual(stats[REPEATER_KEY]["observation_count"], len(rows))
        self.assertEqual(diagnostics["duplicates"], 1)

    def test_geographic_estimation_and_terrain_unavailable_fallback(self):
        observations = synthetic_observations()
        result = estimate_location(observations, grid_size=31)
        self.assertLess(distance_km(
            result["estimated_location"]["lat"], result["estimated_location"]["lon"], *TARGET
        ), 8)
        self.assertGreater(result["uncertainty_radius_km"], 0)
        self.assertEqual(result["terrain_status"], "Terrain unavailable")
        self.assertEqual(result["session_count"], 2)
        diagnostics = diagnose_observations(observations)
        self.assertEqual(diagnostics["failed_thresholds"], [])
        self.assertGreater(diagnostics["maximum_pair_distance_km"], 4)
        self.assertGreater(diagnostics["east_west_spread_km"], 3)
        self.assertGreater(diagnostics["north_south_spread_km"], 3)
        self.assertGreater(diagnostics["geometry_score"], 0.05)
        locations = sorted({(row["lat"], row["lon"]) for row in observations})
        exact_maximum = max(
            distance_km(*first, *second)
            for index, first in enumerate(locations)
            for second in locations[index + 1:]
        )
        self.assertAlmostEqual(diagnostics["maximum_pair_distance_km"], exact_maximum, places=5)

    def test_linear_road_observations_fail_two_dimensional_geometry(self):
        rows = synthetic_observations()
        for row in rows:
            index = int(row["ts"].rsplit("-", 1)[1])
            row["lat"] = TARGET[0] + (index - 3.5) * 0.012
            row["lon"] = TARGET[1]
        diagnostics = diagnose_observations(rows)
        self.assertEqual(diagnostics["observation_count"], 16)
        self.assertEqual(diagnostics["distinct_location_count"], 8)
        self.assertEqual(diagnostics["session_count"], 2)
        self.assertIn("minor_axis_spread", diagnostics["failed_thresholds"])
        self.assertIn("two_dimensional_geometry", diagnostics["failed_thresholds"])
        self.assertAlmostEqual(diagnostics["geometry_score"], 0, places=6)
        with self.assertRaises(InsufficientEvidence) as raised:
            estimate_location(rows)
        self.assertIn("two_dimensional_geometry", raised.exception.diagnostics["failed_thresholds"])

    def test_clustered_observations_fail_absolute_geographic_spread(self):
        rows = synthetic_observations()
        for row in rows:
            index = int(row["ts"].rsplit("-", 1)[1])
            row["lat"] = TARGET[0] + (index % 4) * 0.0005
            row["lon"] = TARGET[1] + (index // 4) * 0.0005
        diagnostics = diagnose_observations(rows)
        self.assertEqual(diagnostics["distinct_location_count"], 8)
        self.assertLess(diagnostics["maximum_pair_distance_km"], 1)
        self.assertIn("major_axis_spread", diagnostics["failed_thresholds"])
        self.assertIn("minor_axis_spread", diagnostics["failed_thresholds"])
        with self.assertRaises(InsufficientEvidence):
            estimate_location(rows)

    def test_dem_without_candidate_coverage_falls_back_to_baseline(self):
        class FakeDataset:
            def close(self):
                pass

        with mock.patch(
            "location_lab._open_dem",
            return_value=([FakeDataset()], "Terrain analysis performed", None),
        ), mock.patch("location_lab._obstruction_fraction", return_value=None):
            result = estimate_location(synthetic_observations(), grid_size=11, dem_dir="/configured-dem")
        self.assertEqual(result["terrain_status"], "Terrain unavailable")
        self.assertIn("did not cover", " ".join(result["warnings"]))
        self.assertIn("estimated_location", result)

    def test_estimates_are_reproducible(self):
        observations = synthetic_observations()
        first = estimate_location(observations, grid_size=21)
        second = estimate_location(observations, grid_size=21)
        self.assertEqual(first, second)

    def test_insufficient_evidence_and_concentrated_geometry(self):
        with self.assertRaises(InsufficientEvidence) as raised:
            estimate_location(synthetic_observations(sessions=("one",))[:5])
        self.assertIn("insufficient_observation_count", raised.exception.diagnostics["failure_categories"])
        unconstrained = synthetic_observations()
        for row in unconstrained:
            row["rssi"] = -95
        with self.assertRaisesRegex(InsufficientEvidence, "do not sufficiently constrain"):
            estimate_location(unconstrained)
        concentrated = []
        for session in ("one", "two"):
            for index in range(8):
                concentrated.append({
                    "session_id": session, "lat": 37.5 + index * 0.0002,
                    "lon": -122.2, "rssi": -90 - index,
                })
        with self.assertRaisesRegex(InsufficientEvidence, "minor_axis_spread"):
            estimate_location(concentrated)

    def test_insufficient_evidence_api_returns_points_and_geometry_diagnostics(self):
        self.import_repeaters()
        rows = synthetic_observations()
        for row in rows:
            index = int(row["ts"].rsplit("-", 1)[1])
            row["lat"] = TARGET[0] + (index - 3.5) * 0.012
            row["lon"] = TARGET[1]
        self.insert_observations(rows)
        response = self.client.post("/api/lab/estimate", json={"repeater_key": REPEATER_KEY})
        result = response.get_json()
        self.assertEqual(response.status_code, 422)
        self.assertEqual(result["observation_count"], 16)
        self.assertEqual(result["distinct_location_count"], 8)
        self.assertEqual(result["session_count"], 2)
        self.assertEqual(len(result["receptions"]), 16)
        self.assertIsNotNone(result["geographic_extent"])
        self.assertIn("two_dimensional_geometry", result["failed_thresholds"])
        self.assertTrue(any("minor_axis_spread" in reason for reason in result["failure_reasons"]))

    def test_validation_distance_and_known_coordinate_leakage_prevention(self):
        self.import_repeaters()
        self.insert_observations(synthetic_observations())
        before = self.client.post("/api/lab/estimate", json={
            "repeater_key": REPEATER_KEY, "grid_size": 21,
        })
        self.assertEqual(before.status_code, 200, before.get_json())
        first = before.get_json()
        expected = distance_km(
            first["estimated_location"]["lat"], first["estimated_location"]["lon"], *TARGET
        )
        self.assertAlmostEqual(first["distance_error_km"], expected, places=10)
        self.assertEqual(len(first["receptions"]), 16)
        self.assertEqual(first["known_location"]["lat"], TARGET[0])

        with server.connect() as connection:
            connection.execute(
                "UPDATE repeaters SET lat=?,lon=? WHERE public_key=?",
                (35.0, -120.0, REPEATER_KEY),
            )
        after = self.client.post("/api/lab/estimate", json={
            "repeater_key": REPEATER_KEY, "grid_size": 21,
        }).get_json()
        self.assertEqual(after["estimated_location"], first["estimated_location"])
        self.assertEqual(after["known_location"], {"lat": 35.0, "lon": -120.0})

    def test_estimation_is_read_only(self):
        self.import_repeaters()
        self.insert_observations(synthetic_observations())
        with server.connect() as connection:
            before = tuple(connection.execute(
                "SELECT (SELECT count(*) FROM observations),(SELECT count(*) FROM sessions),(SELECT count(*) FROM repeaters)"
            ).fetchone())
        self.client.post("/api/lab/estimate", json={"repeater_key": REPEATER_KEY, "grid_size": 21})
        with server.connect() as connection:
            after = tuple(connection.execute(
                "SELECT (SELECT count(*) FROM observations),(SELECT count(*) FROM sessions),(SELECT count(*) FROM repeaters)"
            ).fetchone())
        self.assertEqual(after, before)

    def test_api_validation_and_candidate_observation_limits(self):
        self.import_repeaters()
        bad_grid = self.client.post("/api/lab/estimate", json={
            "repeater_key": REPEATER_KEY, "grid_size": 1000,
        })
        self.assertEqual(bad_grid.status_code, 400)
        invalid_key = self.client.post("/api/lab/estimate", json={"repeater_key": "bad"})
        self.assertEqual(invalid_key.status_code, 400)
        too_many = []
        for index in range(MAX_ESTIMATE_OBSERVATIONS + 1):
            too_many.append({
                "session_id": f"s{index // 151}",
                "lat": 37.5 + (index % 10) * 0.001,
                "lon": -122.2 + (index % 11) * 0.001,
                "rssi": -90,
                "ts": str(index),
            })
        with self.assertRaisesRegex(ValueError, "At most"):
            estimate_location(too_many)
        with self.assertRaisesRegex(ValueError, "grid_size"):
            estimate_location(synthetic_observations(), grid_size=43)
        with mock.patch("location_lab.CALCULATION_TIME_LIMIT_SECONDS", 0):
            with self.assertRaises(EstimationTimeout):
                estimate_location(synthetic_observations(), grid_size=11)
        unknown_parameter = self.client.post("/api/lab/estimate", json={
            "repeater_key": REPEATER_KEY, "grid_size": 11, "known_location": TARGET,
        })
        self.assertEqual(unknown_parameter.status_code, 400)

    def test_no_route_evidence_returns_clear_insufficient_response(self):
        self.import_repeaters()
        response = self.client.post("/api/lab/estimate", json={"repeater_key": REPEATER_KEY})
        self.assertEqual(response.status_code, 422)
        result = response.get_json()
        self.assertEqual(result["error"], "Insufficient evidence")
        self.assertEqual(result["observation_count"], 0)
        self.assertEqual(result["receptions"], [])
        self.assertIn("minimum_observations", result["failed_thresholds"])


if __name__ == "__main__":
    unittest.main()
