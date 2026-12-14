import math
import unittest
from unittest import mock

import numpy as np
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from rasterio.warp import transform

import planning.repeater_planner as repeater_planner
from rf.rf_link_budget import RadioPathParameters, calculate_link_budget
from rf.coverage_screening import (
    create_terrain_work_budget,
    screen_radio_path,
)


def memory_tile(values, nodata=None):
    memory = MemoryFile()
    dataset = memory.open(
        driver="GTiff",
        width=values.shape[1],
        height=values.shape[0],
        count=1,
        dtype="float32",
        crs="EPSG:27700",
        transform=from_origin(300_000, 200_100, 50, 50),
        nodata=nodata,
    )
    dataset.write(values.astype("float32"), 1)
    return memory, dataset


def wgs84(easting, northing):
    longitude, latitude = transform(
        "EPSG:27700", "EPSG:4326", [easting], [northing]
    )
    return latitude[0], longitude[0]


def radio_profile(
    *,
    transmit_power_dbm=20,
    transmit_antenna_gain_dbi=2,
    receive_antenna_gain_dbi=2,
    transmit_system_loss_db=1,
    receive_system_loss_db=1,
    receiver_sensitivity_dbm=-120,
):
    return {
        "transmit_power_dbm": transmit_power_dbm,
        "transmit_antenna_gain_dbi": transmit_antenna_gain_dbi,
        "receive_antenna_gain_dbi": receive_antenna_gain_dbi,
        "transmit_system_loss_db": transmit_system_loss_db,
        "receive_system_loss_db": receive_system_loss_db,
        "receiver_sensitivity_dbm": receiver_sensitivity_dbm,
    }


class CoverageScreeningTests(unittest.TestCase):
    def setUp(self):
        memory, dataset = memory_tile(np.zeros((20, 20), dtype="float32"))
        self.memory = memory
        self.dataset = dataset
        self.first = wgs84(300_025, 200_075)
        self.second = wgs84(300_975, 200_075)
        self.transmitter_profile = radio_profile(
            transmit_power_dbm=20,
            transmit_antenna_gain_dbi=3,
            transmit_system_loss_db=1,
        )
        self.receiver_profile = radio_profile(
            transmit_power_dbm=14,
            transmit_antenna_gain_dbi=1,
            receive_antenna_gain_dbi=4,
            transmit_system_loss_db=2,
            receive_system_loss_db=3,
            receiver_sensitivity_dbm=-120,
        )

    def tearDown(self):
        self.dataset.close()
        self.memory.close()

    def screen(self, **overrides):
        arguments = {
            "transmitter_coordinates": self.first,
            "receiver_coordinates": self.second,
            "transmitter_antenna_height_m": 20,
            "receiver_antenna_height_m": 20,
            "radio_frequency_mhz": 868,
            "transmitter_radio_profile": self.transmitter_profile,
            "receiver_radio_profile": self.receiver_profile,
            "required_link_margin_db": 0,
            "fresnel_clearance_fraction": 0.6,
            "network_assumptions_available": True,
            "datasets": [self.dataset],
        }
        arguments.update(overrides)
        return screen_radio_path(**arguments)

    def test_clear_los_and_fresnel_clearance_produce_conditional_pass(self):
        result = self.screen(direction="transmitter_to_receiver")

        self.assertEqual(result["state"], "pass")
        self.assertTrue(result["geometric_los"])
        self.assertEqual(
            result["fresnel_clearance_status"],
            "sufficient_fresnel_clearance",
        )
        self.assertGreater(result["link_margin_db"], 0)
        self.assertFalse(result["communication_outcome_confirmed"])
        self.assertEqual(result["failure_reasons"], [])
        self.assertEqual(result["unknown_reasons"], [])
        self.assertEqual(result["unassessed_reasons"], [])

    def test_clear_los_with_insufficient_fresnel_clearance_fails(self):
        result = self.screen(
            transmitter_antenna_height_m=4,
            receiver_antenna_height_m=4,
            direction="transmitter_to_receiver",
        )

        self.assertTrue(result["geometric_los"])
        self.assertEqual(
            result["fresnel_clearance_status"],
            "insufficient_fresnel_clearance",
        )
        self.assertEqual(result["state"], "fail")
        self.assertIn("insufficient_fresnel_clearance", result["failure_reasons"])

    def test_geometric_los_obstruction_fails_independently_of_rf_margin(self):
        values = np.zeros((20, 20), dtype="float32")
        values[0, 10] = 100
        self.dataset.write(values, 1)

        result = self.screen(direction="transmitter_to_receiver")

        self.assertFalse(result["geometric_los"])
        self.assertEqual(
            result["fresnel_clearance_status"], "geometric_los_blocked"
        )
        self.assertEqual(result["state"], "fail")
        self.assertGreater(result["link_margin_db"], 0)
        self.assertIn("geometric_los_blocked", result["failure_reasons"])

    def test_radio_margins_use_independently_calculated_fspl_and_endpoint_profiles(self):
        result = self.screen(direction="transmitter_to_receiver")
        distance_m = result["distance_m"]
        expected_path_loss = 20 * math.log10(
            4 * math.pi * distance_m * 868_000_000 / 299_792_458
        )
        expected_received_power = (
            20 + 3 + 2 - 1 - 1 - expected_path_loss
        )
        expected_margin = expected_received_power - (-120)

        self.assertAlmostEqual(
            result["free_space_path_loss_db"], expected_path_loss, places=10
        )
        self.assertAlmostEqual(
            result["predicted_received_power_dbm"], expected_received_power, places=10
        )
        self.assertAlmostEqual(result["link_margin_db"], expected_margin, places=10)
        reference = calculate_link_budget(
            distance_m,
            868_000_000,
            RadioPathParameters(20, 3, 2, 1, 1, -120),
        )
        self.assertEqual(
            result["free_space_path_loss_db"],
            reference.free_space_path_loss_db,
        )
        self.assertEqual(
            result["predicted_received_power_dbm"],
            reference.received_signal_power_dbm,
        )
        self.assertEqual(result["link_margin_db"], reference.link_margin_db)

        weak_receiver = radio_profile(receiver_sensitivity_dbm=-50)
        weak = self.screen(
            receiver_radio_profile=weak_receiver,
            direction="transmitter_to_receiver",
        )
        self.assertLess(weak["link_margin_db"], 0)
        self.assertEqual(weak["state"], "fail")
        self.assertIn(
            "transmitter_to_receiver_link_margin_below_threshold",
            weak["failure_reasons"],
        )

    def test_bidirectional_screen_uses_asymmetric_endpoint_profiles(self):
        weak_receiver = radio_profile(
            transmit_power_dbm=8,
            transmit_antenna_gain_dbi=0,
            transmit_system_loss_db=3,
            receiver_sensitivity_dbm=-120,
        )
        strong_transmitter = radio_profile(receiver_sensitivity_dbm=-45)
        result = self.screen(
            transmitter_radio_profile=strong_transmitter,
            receiver_radio_profile=weak_receiver,
            direction="bidirectional",
        )
        forward = result["directional_results"]["transmitter_to_receiver"]
        reverse = result["directional_results"]["receiver_to_transmitter"]

        self.assertGreater(forward["link_margin_db"], 0)
        self.assertLess(reverse["link_margin_db"], 0)
        self.assertEqual(
            result["minimum_link_margin_db"],
            reverse["link_margin_db"],
        )
        self.assertIsNone(result["link_margin_db"])
        self.assertEqual(result["state"], "fail")
        self.assertIn(
            "receiver_to_transmitter_link_margin_below_threshold",
            result["failure_reasons"],
        )

    def test_missing_radio_parameters_and_network_assumptions_are_unknown(self):
        missing_profile = self.screen(
            receiver_radio_profile={"transmit_power_dbm": 10},
            direction="transmitter_to_receiver",
        )
        self.assertEqual(missing_profile["state"], "unknown")
        self.assertTrue(missing_profile["geometric_los"])
        self.assertIn(
            "receiver_radio_profile_incomplete",
            missing_profile["unknown_reasons"],
        )

        missing_network_assumption = self.screen(
            network_assumptions_available=None,
            direction="transmitter_to_receiver",
        )
        self.assertEqual(missing_network_assumption["state"], "unknown")
        self.assertIn(
            "network_assumptions_not_supplied",
            missing_network_assumption["unknown_reasons"],
        )

    def test_missing_dem_and_nodata_are_unassessed_not_failed(self):
        missing = self.screen(datasets=[])
        self.assertEqual(missing["state"], "unassessed")
        self.assertIsNone(missing["geometric_los"])
        self.assertEqual(missing["terrain_failure_reason"], "dem_missing")

        nodata_memory, nodata_dataset = memory_tile(
            np.full((20, 20), -9999.0, dtype="float32"), nodata=-9999
        )
        try:
            nodata = self.screen(datasets=[nodata_dataset])
        finally:
            nodata_dataset.close()
            nodata_memory.close()
        self.assertEqual(nodata["state"], "unassessed")
        self.assertIsNone(nodata["geometric_los"])
        self.assertEqual(nodata["terrain_failure_reason"], "nodata")

    def test_shared_budget_exhaustion_is_unassessed_and_reusable(self):
        budget = create_terrain_work_budget(maximum=1)
        first = self.screen(budget=budget)
        self.assertEqual(first["state"], "unassessed")
        self.assertEqual(first["terrain_failure_reason"], "work_budget_exhausted")
        self.assertEqual(first["terrain_work_remaining"], 1)

        self.assertEqual(
            create_terrain_work_budget(maximum=200_000).remaining, 200_000
        )
        self.assertEqual(
            create_terrain_work_budget(maximum=800_000).remaining, 800_000
        )
        self.assertEqual(create_terrain_work_budget().remaining, 100_000)
        with self.assertRaises(ValueError):
            create_terrain_work_budget(maximum=800_001)

    def test_expired_deadline_stops_before_injected_terrain_evaluation(self):
        evaluator = mock.Mock(
            side_effect=AssertionError("expired deadline must stop terrain work")
        )
        result = self.screen(
            datasets=None,
            terrain_evaluator=evaluator,
            deadline=0,
        )

        evaluator.assert_not_called()
        self.assertEqual(result["state"], "unassessed")
        self.assertEqual(result["terrain_failure_reason"], "deadline_exhausted")

    def test_injected_terrain_evaluator_is_called_once_with_shared_controls(self):
        evaluator = mock.Mock(
            return_value={
                "geometric_los": True,
                "fresnel_status": "sufficient_fresnel_clearance",
                "minimum_fresnel_clearance_m": 6.0,
                "minimum_fresnel_clearance_ratio": 0.8,
                "terrain_failure_reason": None,
            }
        )
        budget = create_terrain_work_budget()
        result = self.screen(
            datasets=None,
            terrain_evaluator=evaluator,
            budget=budget,
            deadline=1e20,
            direction="transmitter_to_receiver",
        )

        evaluator.assert_called_once()
        self.assertEqual(
            evaluator.call_args.kwargs["radio_frequency_mhz"], 868
        )
        self.assertIs(evaluator.call_args.kwargs["budget"], budget)
        self.assertEqual(result["state"], "pass")
        self.assertEqual(result["minimum_fresnel_clearance_ratio"], 0.8)

    def test_invalid_coordinates_and_radio_settings_are_rejected(self):
        invalid_cases = (
            {"transmitter_coordinates": (91, 0)},
            {"receiver_coordinates": (0, 181)},
            {"transmitter_antenna_height_m": -1},
            {"radio_frequency_mhz": 0},
            {"radio_frequency_mhz": math.inf},
            {"required_link_margin_db": math.nan},
            {"fresnel_clearance_fraction": 1.01},
            {"receiver_radio_profile": radio_profile(receive_system_loss_db=-1)},
            {"network_assumptions_available": 1},
        )
        for overrides in invalid_cases:
            with self.subTest(overrides=overrides), self.assertRaises(
                (TypeError, ValueError)
            ):
                self.screen(**overrides)

    def test_zero_distance_is_explicitly_unknown_without_fspl(self):
        result = self.screen(
            receiver_coordinates=self.first,
            direction="transmitter_to_receiver",
        )

        self.assertEqual(result["state"], "unknown")
        self.assertEqual(result["distance_m"], 0)
        self.assertIsNone(result["free_space_path_loss_db"])
        self.assertIsNone(result["predicted_received_power_dbm"])
        self.assertIn("zero_distance_link", result["unknown_reasons"])

    def test_antimeridian_path_is_unassessed_without_dem_sampling(self):
        evaluator = mock.Mock(
            side_effect=AssertionError("unsupported path must not be sampled")
        )
        result = self.screen(
            transmitter_coordinates=(10, 179.9),
            receiver_coordinates=(10, -179.9),
            terrain_evaluator=evaluator,
            datasets=None,
        )

        evaluator.assert_not_called()
        self.assertEqual(result["state"], "unassessed")
        self.assertIsNone(result["geometric_los"])
        self.assertEqual(
            result["terrain_failure_reason"], "antimeridian_path_unsupported"
        )

    def test_bidirectional_assessment_performs_one_shared_terrain_pass(self):
        with mock.patch(
            "planning.repeater_planner._los_analysis",
            wraps=repeater_planner._los_analysis,
        ) as los_analysis:
            result = self.screen(direction="bidirectional")

        los_analysis.assert_called_once()
        self.assertEqual(result["state"], "pass")
        self.assertEqual(
            set(result["directional_results"]),
            {"transmitter_to_receiver", "receiver_to_transmitter"},
        )

    def test_repeated_screening_results_are_deterministic(self):
        first = self.screen(direction="bidirectional")
        second = self.screen(direction="bidirectional")
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
