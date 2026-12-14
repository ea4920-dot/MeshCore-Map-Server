import math
import unittest

from rf.rf_link_budget import (
    RadioPathParameters,
    calculate_bidirectional_link_budget,
    calculate_link_budget,
    calculate_link_margin_db,
    estimate_receiver_sensitivity_dbm,
    free_space_path_loss_db,
    received_signal_power_dbm,
)


class RFLinkBudgetTests(unittest.TestCase):
    def test_free_space_path_loss_matches_independent_reference_values(self):
        # Standard free-space reference values rounded to 0.01 dB.
        self.assertAlmostEqual(
            free_space_path_loss_db(1, 1_000_000_000),
            32.45,
            delta=0.01,
        )
        self.assertAlmostEqual(
            free_space_path_loss_db(1000, 868_000_000),
            91.22,
            delta=0.02,
        )

    def test_path_loss_scales_by_twenty_db_per_decade(self):
        at_100_m = free_space_path_loss_db(100, 868_000_000)
        at_1_km = free_space_path_loss_db(1000, 868_000_000)
        at_868_mhz = free_space_path_loss_db(1000, 868_000_000)
        at_8_68_ghz = free_space_path_loss_db(1000, 8_680_000_000)
        self.assertAlmostEqual(at_1_km - at_100_m, 20, places=12)
        self.assertAlmostEqual(at_8_68_ghz - at_868_mhz, 20, places=12)

    def test_received_power_uses_explicit_transmit_receive_gains_and_losses(self):
        parameters = RadioPathParameters(
            transmit_power_dbm=20,
            transmit_antenna_gain_dbi=2,
            receive_antenna_gain_dbi=3,
            transmit_system_loss_db=1,
            receive_system_loss_db=2,
            receiver_sensitivity_dbm=-100,
        )
        self.assertEqual(received_signal_power_dbm(parameters, 100), -78)
        result = calculate_link_budget(1000, 868_000_000, parameters)
        self.assertAlmostEqual(result.free_space_path_loss_db, 91.22, delta=0.02)
        self.assertAlmostEqual(result.received_signal_power_dbm, -69.22, delta=0.02)
        self.assertAlmostEqual(result.link_margin_db, 30.78, delta=0.02)

    def test_thermal_noise_sensitivity_uses_supplied_bandwidth_nf_and_snr(self):
        result = estimate_receiver_sensitivity_dbm(
            bandwidth_hz=125_000,
            noise_figure_db=6,
            required_snr_db=-7.5,
        )
        self.assertAlmostEqual(result, -124.53, delta=0.01)

    def test_link_margin_can_be_positive_or_negative(self):
        self.assertEqual(calculate_link_margin_db(-90, -100), 10)
        self.assertEqual(calculate_link_margin_db(-110, -100), -10)

    def test_bidirectional_links_use_independent_directional_parameters(self):
        a_to_b = RadioPathParameters(
            transmit_power_dbm=20,
            transmit_antenna_gain_dbi=3,
            receive_antenna_gain_dbi=2,
            transmit_system_loss_db=1,
            receive_system_loss_db=1,
            receiver_sensitivity_dbm=-110,
        )
        b_to_a = RadioPathParameters(
            transmit_power_dbm=14,
            transmit_antenna_gain_dbi=1,
            receive_antenna_gain_dbi=0,
            transmit_system_loss_db=2,
            receive_system_loss_db=3,
            receiver_sensitivity_dbm=-105,
        )
        result = calculate_bidirectional_link_budget(
            1000, 868_000_000, a_to_b, b_to_a
        )
        self.assertGreater(result.a_to_b.link_margin_db, result.b_to_a.link_margin_db)
        self.assertAlmostEqual(result.a_to_b.link_margin_db, 41.78, delta=0.02)
        self.assertAlmostEqual(result.b_to_a.link_margin_db, 23.78, delta=0.02)
        self.assertEqual(
            result.minimum_link_margin_db, result.b_to_a.link_margin_db
        )

    def test_missing_radio_parameters_are_not_replaced_with_zero(self):
        with self.assertRaises(TypeError):
            RadioPathParameters()
        for field in (
            "transmit_power_dbm",
            "transmit_antenna_gain_dbi",
            "receive_antenna_gain_dbi",
            "transmit_system_loss_db",
            "receive_system_loss_db",
            "receiver_sensitivity_dbm",
        ):
            values = {
                "transmit_power_dbm": 20,
                "transmit_antenna_gain_dbi": 2,
                "receive_antenna_gain_dbi": 2,
                "transmit_system_loss_db": 0,
                "receive_system_loss_db": 0,
                "receiver_sensitivity_dbm": -120,
            }
            values[field] = None
            with self.subTest(field=field), self.assertRaises(ValueError):
                RadioPathParameters(**values)

    def test_invalid_frequency_distance_and_nonfinite_values_are_rejected(self):
        for invalid in (0, -1, math.nan, math.inf, -math.inf):
            with self.subTest(distance=invalid), self.assertRaises(ValueError):
                free_space_path_loss_db(invalid, 868_000_000)
            with self.subTest(frequency=invalid), self.assertRaises(ValueError):
                free_space_path_loss_db(100, invalid)
        for invalid in (0, -1, math.nan, math.inf):
            with self.subTest(bandwidth=invalid), self.assertRaises(ValueError):
                estimate_receiver_sensitivity_dbm(invalid, 6, -7.5)
        with self.assertRaises(ValueError):
            estimate_receiver_sensitivity_dbm(125_000, -1, -7.5)
        with self.assertRaises(ValueError):
            estimate_receiver_sensitivity_dbm(125_000, 6, math.nan)

    def test_invalid_radio_parameters_and_units_are_rejected(self):
        values = {
            "transmit_power_dbm": 20,
            "transmit_antenna_gain_dbi": 2,
            "receive_antenna_gain_dbi": 2,
            "transmit_system_loss_db": 0,
            "receive_system_loss_db": 0,
            "receiver_sensitivity_dbm": -120,
        }
        for field in values:
            for invalid in (math.nan, math.inf, -math.inf):
                with self.subTest(field=field, value=invalid), self.assertRaises(ValueError):
                    RadioPathParameters(**{**values, field: invalid})
        with self.assertRaises(ValueError):
            RadioPathParameters(**{**values, "transmit_system_loss_db": -0.1})
        with self.assertRaises(ValueError):
            received_signal_power_dbm(values, 100)
        parameters = RadioPathParameters(**values)
        with self.assertRaises(ValueError):
            received_signal_power_dbm(parameters, math.nan)
        with self.assertRaises(ValueError):
            calculate_link_margin_db(math.nan, -120)
        with self.assertRaises(ValueError):
            calculate_link_margin_db(-100, math.inf)
        with self.assertRaises(ValueError):
            free_space_path_loss_db(10**1000, 868_000_000)

    def test_zero_distance_is_explicitly_undefined(self):
        with self.assertRaisesRegex(ValueError, "distance_m must be greater than zero"):
            free_space_path_loss_db(0, 868_000_000)
        with self.assertRaisesRegex(ValueError, "distance_m must be greater than zero"):
            calculate_link_budget(
                0,
                868_000_000,
                RadioPathParameters(20, 2, 2, 0, 0, -120),
            )

    def test_log_domain_calculation_is_finite_for_extreme_distances(self):
        short_path = free_space_path_loss_db(1e-200, 868_000_000)
        long_path = free_space_path_loss_db(1e200, 868_000_000)
        extreme_path = free_space_path_loss_db(1e308, 1e308)
        self.assertTrue(math.isfinite(short_path))
        self.assertTrue(math.isfinite(long_path))
        self.assertTrue(math.isfinite(extreme_path))
        self.assertLess(short_path, long_path)

    def test_outputs_are_deterministic_for_repeated_calculations(self):
        parameters = RadioPathParameters(20, 2, 2, 1, 1, -120)
        first = calculate_link_budget(1000, 868_000_000, parameters)
        for _ in range(100):
            self.assertEqual(
                calculate_link_budget(1000, 868_000_000, parameters),
                first,
            )


if __name__ == "__main__":
    unittest.main()
