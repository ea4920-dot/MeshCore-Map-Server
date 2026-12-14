import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_initial_data = tempfile.TemporaryDirectory(prefix="meshcore-assessment-api-import-")
os.environ["DATA_DIR"] = _initial_data.name

import app as server
import rf.coverage_assessment as coverage_assessment


REPEATER_KEY = "ab" * 32


def radio_profile(power=20):
    return {
        "transmit_power_dbm": power,
        "transmit_antenna_gain_dbi": 2,
        "receive_antenna_gain_dbi": 2,
        "transmit_system_loss_db": 1,
        "receive_system_loss_db": 1,
        "receiver_sensitivity_dbm": -120,
    }


class CoverageAssessmentApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            prefix="meshcore-assessment-api-test-"
        )
        server.DB = Path(self.temp.name) / "wardriver.sqlite"
        server.init()
        self.client = server.app.test_client()

    def tearDown(self):
        self.temp.cleanup()

    def body(self, **overrides):
        document = {
            "boundary": {
                "west": -0.002,
                "south": -0.002,
                "east": 0.002,
                "north": 0.002,
            },
            "cell_size_m": 2_000,
            "active_repeater_ids": None,
            "proposed_repeater": {
                "coordinates": [0.01, 0.01],
                "antenna_height_m": 20,
                "radio_profile": radio_profile(),
            },
            "receiver_radio_profile": radio_profile(5),
            "receiver_antenna_height_m": 3,
            "radio_frequency_mhz": 868,
            "fresnel_clearance_fraction": 0.6,
            "required_link_margin_db": 0,
            "direction": "bidirectional",
        }
        document.update(overrides)
        return document

    def no_dem(self):
        return [], "Terrain unavailable", "No local DEM data is available"

    def insert_repeater(self, *, latitude=0.02, longitude=0.02):
        with server.connect() as connection:
            connection.execute(
                "INSERT INTO repeaters(public_key,name,lat,lon) VALUES(?,?,?,?)",
                (REPEATER_KEY, "Existing repeater", latitude, longitude),
            )

    @staticmethod
    def passing_screen(**_kwargs):
        return {
            "state": "pass",
            "failure_reasons": [],
            "unknown_reasons": [],
            "unassessed_reasons": [],
            "terrain_failure_reason": None,
        }

    def test_unknown_and_empty_active_scenarios_are_distinct(self):
        with mock.patch("app._open_dem", return_value=self.no_dem()):
            unknown = self.client.post(
                "/api/lab/coverage-assessment", json=self.body()
            )
            empty = self.client.post(
                "/api/lab/coverage-assessment",
                json=self.body(active_repeater_ids=[]),
            )

        self.assertEqual(unknown.status_code, 200, unknown.get_json())
        self.assertEqual(empty.status_code, 200, empty.get_json())
        unknown_result = unknown.get_json()
        empty_result = empty.get_json()
        self.assertEqual(
            unknown_result["existing_unknown_area_m2"],
            unknown_result["total_assessment_area_m2"],
        )
        self.assertEqual(unknown_result["candidate_backhaul"]["state"], "unknown")
        self.assertEqual(empty_result["existing_unknown_area_m2"], 0)
        self.assertEqual(empty_result["candidate_backhaul"]["state"], "fail")
        self.assertEqual(
            empty_result["existing_scenario_pass_area_m2"], 0
        )
        self.assertEqual(
            unknown_result["proposed_local_unassessed_area_m2"],
            unknown_result["total_assessment_area_m2"],
        )
        self.assertEqual(
            unknown_result["terrain_data"]["status"], "Terrain unavailable"
        )

    def test_selected_active_repeater_and_explicit_profiles_are_used_read_only(self):
        self.insert_repeater()
        existing_profile = radio_profile(14)
        with mock.patch("app._open_dem", return_value=self.no_dem()), mock.patch(
            "rf.coverage_assessment.screen_radio_path",
            side_effect=self.passing_screen,
        ) as screen:
            response = self.client.post(
                "/api/lab/coverage-assessment",
                json=self.body(
                    active_repeater_ids=[REPEATER_KEY],
                    existing_antenna_height_m=12,
                    existing_radio_profiles={
                        REPEATER_KEY: existing_profile,
                    },
                ),
            )

        self.assertEqual(response.status_code, 200, response.get_json())
        result = response.get_json()
        self.assertEqual(
            result["conditional_network_connected_additional_area_m2"], 0
        )
        self.assertEqual(result["candidate_backhaul"]["state"], "pass")
        self.assertGreater(result["existing_scenario_pass_area_m2"], 0)
        baseline_calls = [
            call for call in screen.call_args_list
            if call.kwargs["transmitter_coordinates"] == (0.02, 0.02)
        ]
        backhaul_calls = [
            call for call in screen.call_args_list
            if call.kwargs["receiver_coordinates"] == (0.02, 0.02)
        ]
        self.assertTrue(baseline_calls)
        self.assertTrue(backhaul_calls)
        self.assertTrue(all(
            call.kwargs["transmitter_radio_profile"] == existing_profile
            for call in baseline_calls
        ))
        self.assertTrue(all(
            call.kwargs["transmitter_radio_profile"] == radio_profile()
            for call in backhaul_calls
        ))
        self.assertNotIn("payload_hex", response.get_data(as_text=True))
        self.assertEqual(self.client.get("/api/coverage").status_code, 200)

    def test_invalid_requests_and_excessive_workloads_are_rejected(self):
        with mock.patch("app._open_dem", return_value=self.no_dem()):
            invalid = (
                self.body(boundary={"west": 0, "south": 0, "east": 0, "north": 1}),
                self.body(cell_size_m=0),
                self.body(active_repeater_ids=["not-a-public-key"]),
                self.body(radio_frequency_mhz=float("nan")),
                self.body(radio_frequency_mhz=10**400),
                self.body(proposed_repeater={"coordinates": [91, 0], "antenna_height_m": 10}),
            )
            responses = [
                self.client.post("/api/lab/coverage-assessment", json=document)
                for document in invalid
            ]
            excessive = (
                self.body(max_cells=server.MAX_ASSESSMENT_CELLS + 1),
                self.body(
                    max_path_evaluations=server.MAX_PATH_EVALUATIONS + 1
                ),
            )
            excessive_responses = [
                self.client.post("/api/lab/coverage-assessment", json=document)
                for document in excessive
            ]
            too_many_cells = self.client.post(
                "/api/lab/coverage-assessment",
                json=self.body(cell_size_m=1),
            )

        self.assertTrue(all(response.status_code == 400 for response in responses))
        self.assertTrue(
            all(response.status_code == 413 for response in excessive_responses)
        )
        self.assertEqual(too_many_cells.status_code, 413, too_many_cells.get_json())
        missing_fields = self.client.post(
            "/api/lab/coverage-assessment", json={"cell_size_m": 100}
        )
        self.assertEqual(missing_fields.status_code, 400)
        not_json = self.client.post(
            "/api/lab/coverage-assessment",
            data="not json",
            content_type="text/plain",
        )
        self.assertEqual(not_json.status_code, 400)

    def test_missing_selected_directory_entries_and_coordinates_are_not_failures(self):
        missing = self.client.post(
            "/api/lab/coverage-assessment",
            json=self.body(
                active_repeater_ids=[REPEATER_KEY],
                existing_antenna_height_m=10,
            ),
        )
        self.assertEqual(missing.status_code, 422)

        self.insert_repeater(latitude=None, longitude=None)
        invalid_coordinates = self.client.post(
            "/api/lab/coverage-assessment",
            json=self.body(
                active_repeater_ids=[REPEATER_KEY],
                existing_antenna_height_m=10,
            ),
        )
        self.assertEqual(invalid_coordinates.status_code, 422)

    def test_directory_scan_and_selected_repeater_limits_are_bounded(self):
        with mock.patch("app.MAX_ASSESSMENT_DIRECTORY_SCAN", 1):
            self.insert_repeater()
            with server.connect() as connection:
                connection.execute(
                    "INSERT INTO repeaters(public_key,name,lat,lon) VALUES(?,?,?,?)",
                    ("cd" * 32, "Second repeater", 0.02, 0.02),
                )
            response = self.client.post(
                "/api/lab/coverage-assessment",
                json=self.body(
                    active_repeater_ids=[REPEATER_KEY],
                    existing_antenna_height_m=10,
                ),
            )
        self.assertEqual(response.status_code, 413)

    def test_repeater_options_are_directory_only_and_exclude_invalid_coordinates(self):
        self.insert_repeater()
        with server.connect() as connection:
            connection.execute(
                "INSERT INTO repeaters(public_key,name,lat,lon) VALUES(?,?,?,?)",
                ("cd" * 32, "Unlocated repeater", None, None),
            )

        response = self.client.get(
            "/api/lab/coverage-assessment/repeaters"
        )

        self.assertEqual(response.status_code, 200, response.get_json())
        result = response.get_json()
        self.assertEqual(result["directory_count"], 2)
        self.assertEqual(result["repeaters_with_valid_coordinates"], 1)
        self.assertEqual(result["unavailable_coordinate_count"], 1)
        self.assertEqual(
            result["repeaters"][0],
            {
                "public_key": REPEATER_KEY,
                "name": "Existing repeater",
                "lat": 0.02,
                "lon": 0.02,
            },
        )
        self.assertNotIn("payload_hex", response.get_data(as_text=True))
        with mock.patch("app.MAX_ASSESSMENT_DIRECTORY_SCAN", 1):
            limited = self.client.get(
                "/api/lab/coverage-assessment/repeaters"
            )
        self.assertEqual(limited.status_code, 413)


if __name__ == "__main__":
    unittest.main()
