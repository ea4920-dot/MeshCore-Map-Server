import unittest
from unittest.mock import patch
from planning.repeater_planner import _los_analysis, _TerrainWorkBudget

class NativeRoutingTests(unittest.TestCase):
    def test_native_bypasses_legacy_sampling(self):
        with patch.dict('os.environ', {'RF_CRC_ENGINE':'full', 'RF_PROPAGATION_MODEL':'crc_p1812'}), patch('rf.crc_engine_config.native_point_profile', return_value=(120., [100., 100., 100.])), patch('planning.repeater_planner._los_sampling_fractions', side_effect=AssertionError('legacy sampling')):
            result = _los_analysis([], (51., -1.), (51.01, -1.), 12, 2)
        self.assertEqual(result['basic_transmission_loss_db'], 120.)
        self.assertNotIn('diffraction_loss_db', result)

    def test_unknown_is_not_legacy_fallback(self):
        budget = _TerrainWorkBudget()
        def missing(*args):
            budget.mark_unavailable('native_terrain_missing')
        with patch.dict('os.environ', {'RF_CRC_ENGINE':'full', 'RF_PROPAGATION_MODEL':'crc_p1812'}), patch('rf.crc_engine_config.native_point_profile', side_effect=missing), patch('planning.repeater_planner._los_sampling_fractions', side_effect=AssertionError('legacy sampling')):
            result = _los_analysis([], (51., -1.), (51.01, -1.), 12, 2, budget=budget)
        self.assertIsNone(result['geometric_los'])
        self.assertEqual(result['terrain_failure_reason'], 'native_terrain_missing')

    def test_native_geometry_uses_native_profile_without_legacy_sampling(self):
        for elevations, expected in (([100., 100., 100.], True),
                                     ([100., 200., 100.], False)):
            with patch.dict('os.environ', {'RF_CRC_ENGINE':'full', 'RF_PROPAGATION_MODEL':'crc_p1812', 'RF_NUMERIC_ENGINE':'python'}), patch('rf.crc_engine_config.native_point_profile', return_value=(120., elevations)), patch('planning.repeater_planner._los_sampling_fractions', side_effect=AssertionError('legacy sampling')):
                result = _los_analysis([], (51., -1.), (51.01, -1.), 12, 2, calculate_fresnel=False)
            self.assertIs(result['geometric_los'], expected)
            self.assertNotIn('basic_transmission_loss_db', result)
            self.assertIsNone(result['minimum_fresnel_clearance_ratio'])

    def test_native_geometry_missing_does_not_fall_back(self):
        budget = _TerrainWorkBudget()
        def missing(*args):
            budget.mark_unavailable('native_terrain_missing')
        with patch.dict('os.environ', {'RF_CRC_ENGINE':'full', 'RF_PROPAGATION_MODEL':'crc_p1812'}), patch('rf.crc_engine_config.native_point_profile', side_effect=missing), patch('planning.repeater_planner._los_sampling_fractions', side_effect=AssertionError('legacy sampling')):
            result = _los_analysis([], (51., -1.), (51.01, -1.), 12, 2, budget=budget, calculate_fresnel=False)
        self.assertIsNone(result['geometric_los'])
        self.assertEqual(result['terrain_failure_reason'], 'native_terrain_missing')
