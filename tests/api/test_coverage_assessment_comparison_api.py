import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_initial_data = tempfile.TemporaryDirectory(
    prefix="meshcore-assessment-comparison-import-"
)
os.environ["DATA_DIR"] = _initial_data.name

import app as server


def passing_screen(**_kwargs):
    return {
        "state": "pass",
        "failure_reasons": [],
        "unknown_reasons": [],
        "unassessed_reasons": [],
        "terrain_failure_reason": None,
    }


def radio_profile():
    return {
        "transmit_power_dbm": 20,
        "transmit_antenna_gain_dbi": 2,
        "receive_antenna_gain_dbi": 2,
        "transmit_system_loss_db": 1,
        "receive_system_loss_db": 1,
        "receiver_sensitivity_dbm": -120,
    }


class CoverageAssessmentComparisonApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(
            prefix="meshcore-assessment-comparison-test-"
        )
        server.DB = Path(self.temp.name) / "wardriver.sqlite"
        server.init()
        self.client = server.app.test_client()

    def tearDown(self):
        self.temp.cleanup()

    def body(self, **overrides):
        document = {
            "assessment": {
                "boundary": {
                    "west": -0.02,
                    "south": -0.02,
                    "east": 0.02,
                    "north": 0.02,
                },
                "cell_size_m": 2_000,
                "active_repeater_ids": [],
                "receiver_antenna_height_m": 3,
                "radio_frequency_mhz": 868,
                "fresnel_clearance_fraction": 0.6,
                "required_link_margin_db": 0,
            },
            "candidates": [
                {
                    "candidate_id": "site-b",
                    "coordinates": [0.01, 0.01],
                    "antenna_height_m": 10,
                },
                {
                    "candidate_id": "site-a",
                    "coordinates": [-0.01, -0.01],
                    "antenna_height_m": 10,
                },
            ],
        }
        document.update(overrides)
        return document

    def post(self, document):
        with mock.patch(
            "app._open_dem",
            return_value=([], "Terrain unavailable", "No local DEM data"),
        ), mock.patch(
            "rf.coverage_assessment.screen_radio_path",
            side_effect=passing_screen,
        ):
            return self.client.post(
                "/api/lab/coverage-assessment/compare",
                json=document,
            )

    def test_comparison_is_deterministic_ordered_and_keeps_legacy_scenario_states(self):
        first = self.post(self.body())
        second = self.post(
            self.body(candidates=list(reversed(self.body()["candidates"])))
        )

        self.assertEqual(first.status_code, 200, first.get_json())
        self.assertEqual(second.status_code, 200, second.get_json())
        first_result = first.get_json()
        second_result = second.get_json()
        self.assertEqual(first_result, second_result)
        self.assertEqual(
            [candidate["candidate_id"] for candidate in first_result["candidates"]],
            ["site-a", "site-b"],
        )
        self.assertIsNone(first_result["ranking"])
        self.assertFalse(first_result["confirmed_coverage_or_ack_probability"])
        self.assertTrue(first_result["comparison_complete"])
        self.assertGreater(
            first_result["candidates"][0]["definite_additional_local_area_m2"],
            0,
        )
        self.assertEqual(
            first_result["candidates"][0]["assessment"][
                "existing_scenario_pass_area_m2"
            ],
            0,
        )
        self.assertTrue(all(
            candidate["candidate_backhaul"]["state"] == "fail"
            for candidate in first_result["candidates"]
        ))

    def test_unknown_baseline_remains_unresolved_for_every_candidate(self):
        document = self.body()
        document["assessment"]["active_repeater_ids"] = None

        response = self.post(document)

        self.assertEqual(response.status_code, 200, response.get_json())
        for candidate in response.get_json()["candidates"]:
            self.assertEqual(candidate["definite_additional_local_area_m2"], 0)
            self.assertGreater(
                candidate["unresolved_candidate_pass_area_m2"], 0
            )
            self.assertEqual(candidate["candidate_backhaul"]["state"], "unknown")

    def test_total_path_budget_bounds_all_candidates_and_preserves_cell_domains(self):
        document = self.body(max_total_path_evaluations=7)

        response = self.post(document)

        self.assertEqual(response.status_code, 200, response.get_json())
        result = response.get_json()
        self.assertLessEqual(result["total_path_evaluations"], 7)
        self.assertEqual(result["computation_limits"]["per_candidate_path_limit"], 3)
        self.assertFalse(result["comparison_complete"])
        for candidate in result["candidates"]:
            assessment = candidate["assessment"]
            self.assertEqual(assessment["cell_count"], assessment["grid"]["cell_count"])
            self.assertEqual(assessment["path_evaluations"], 3)
            self.assertEqual(
                assessment["computation_limits"]["status"],
                "path_evaluation_limit",
            )

    def test_comparison_reuses_completed_baseline_paths_across_candidates(self):
        repeater_key = "ab" * 32
        with server.connect() as connection:
            connection.execute(
                "INSERT INTO repeaters(public_key,name,lat,lon) VALUES(?,?,?,?)",
                (repeater_key, "Selected active repeater", 0.03, 0.03),
            )
        document = self.body()
        document["assessment"].update({
            "active_repeater_ids": [repeater_key],
            "existing_antenna_height_m": 12,
            "existing_radio_profiles": {repeater_key: radio_profile()},
        })

        with mock.patch(
            "app._open_dem",
            return_value=([], "Terrain unavailable", "No local DEM data"),
        ), mock.patch(
            "rf.coverage_assessment.screen_radio_path",
            side_effect=passing_screen,
        ):
            response = self.client.post(
                "/api/lab/coverage-assessment/compare",
                json=document,
            )

        self.assertEqual(response.status_code, 200, response.get_json())
        result = response.get_json()
        first, second = result["candidates"]
        cell_count = first["assessment"]["cell_count"]
        self.assertEqual(first["assessment"]["existing_state_cache_hits"], 0)
        self.assertEqual(second["assessment"]["existing_state_cache_hits"], cell_count)
        self.assertEqual(
            result["total_path_evaluations"],
            cell_count * 3 + 2,
        )

    def test_native_comparison_shares_site_scope_and_baseline(self):
        from rf.crc_engine_config import native_area_enabled, native_grid_enabled
        repeater_key = "ab" * 32
        with server.connect() as connection:
            connection.execute(
                "INSERT INTO repeaters(public_key,name,lat,lon) VALUES(?,?,?,?)",
                (repeater_key, "Selected active repeater", 0.03, 0.03),
            )
        document = self.body()
        document["assessment"].update({
            "active_repeater_ids": [repeater_key],
            "existing_antenna_height_m": 12,
            "existing_radio_profiles": {repeater_key: radio_profile()},
        })
        def scoped_screen(**kwargs):
            self.assertTrue(native_area_enabled())
            self.assertTrue(native_grid_enabled())
            return passing_screen(**kwargs)

        env = dict(RF_CRC_ENGINE="full", RF_PROPAGATION_MODEL="crc_p1812",
                   RF_CRC_SITE_AREA="1", RF_CRC_NATIVE_AREA="0",
                   RF_CRC_NATIVE_GRID="0")
        with mock.patch.dict(os.environ, env), mock.patch(
            "app._open_dem", return_value=([], "Terrain unavailable", None),
        ), mock.patch("rf.crc_engine_config.prepare_native_area", return_value=None), mock.patch(
            "rf.coverage_assessment.screen_radio_path", side_effect=scoped_screen,
        ):
            response = self.client.post("/api/lab/coverage-assessment/compare", json=document)
            self.assertFalse(native_area_enabled())
            self.assertFalse(native_grid_enabled())
        self.assertEqual(response.status_code, 200, response.get_json())
        first, second = [c["assessment"] for c in response.get_json()["candidates"]]
        self.assertEqual(first["grid"], second["grid"])
        self.assertEqual(second["existing_state_cache_hits"], first["cell_count"])

    def test_small_medium_and_large_comparisons_stay_bounded_and_conserve_domain(self):
        cases = ((5_000, 1), (1_000, 20), (150, 800))

        for cell_size, minimum_cells in cases:
            with self.subTest(cell_size_m=cell_size), mock.patch(
                "app._open_dem",
                return_value=([], "Terrain unavailable", "No local DEM data"),
            ), mock.patch(
                "rf.coverage_assessment.screen_radio_path",
                side_effect=passing_screen,
            ):
                document = self.body()
                document["assessment"]["cell_size_m"] = cell_size
                response = self.client.post(
                    "/api/lab/coverage-assessment/compare",
                    json=document,
                )

            self.assertEqual(response.status_code, 200, response.get_json())
            result = response.get_json()
            self.assertLessEqual(
                result["total_path_evaluations"],
                result["computation_limits"]["max_total_path_evaluations"],
            )
            for candidate in result["candidates"]:
                assessment = candidate["assessment"]
                self.assertGreaterEqual(assessment["cell_count"], minimum_cells)
                self.assertEqual(
                    assessment["cell_count"], assessment["grid"]["cell_count"]
                )
                self.assertEqual(
                    assessment["total_assessment_area_m2"],
                    result["total_assessment_area_m2"],
                )

    def test_invalid_candidates_and_excessive_comparisons_are_rejected(self):
        invalid = (
            self.body(candidates=[]),
            self.body(candidates=self.body()["candidates"][:1]),
            self.body(
                candidates=[
                    self.body()["candidates"][0],
                    self.body()["candidates"][0],
                ]
            ),
            self.body(
                candidates=self.body()["candidates"] + [
                    {
                        "candidate_id": f"site-{index}",
                        "coordinates": [index * 0.001, index * 0.001],
                        "antenna_height_m": 10,
                    }
                    for index in range(4)
                ]
            ),
            self.body(max_total_path_evaluations=1),
        )
        statuses = [self.post(document).status_code for document in invalid]

        self.assertEqual(statuses, [400, 400, 400, 413, 413])


if __name__ == "__main__":
    unittest.main()
