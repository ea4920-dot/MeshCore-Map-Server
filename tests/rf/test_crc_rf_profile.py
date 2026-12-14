import unittest
from rf.crc_engine_config import apply_rf_profile, EngineConfig


class RFProfileTests(unittest.TestCase):
    def test_absent_and_custom_are_unchanged(self):
        for env in ({}, {'RF_PROFILE': 'custom', 'RF_CRC_ENGINE': 'legacy'}):
            before = dict(env)
            self.assertEqual(apply_rf_profile(env), 'custom')
            self.assertEqual(env, before)

    def test_native_defaults(self):
        env = {'RF_PROFILE': 'native', 'RF_CRC_TERRAIN_DIR': '/terrain'}
        apply_rf_profile(env)
        self.assertEqual(EngineConfig.from_env(env).mode, 'full')
        for key in ('RF_CRC_NATIVE_GRID', 'RF_CRC_NATIVE_STRESS',
                    'RF_CRC_SITE_AREA', 'RF_CRC_SITE_FAST_AREA', 'RF_CRC_SITE_STRESS'):
            self.assertEqual(env[key], '1')
        self.assertEqual(env['RF_CRC_NATIVE_AREA'], '0')
        self.assertEqual(env['RF_C3_WORKERS'], '1')
        self.assertEqual(env['RF_NUMERIC_ENGINE'], 'rust')
        self.assertNotIn('COVERAGE_TERRAIN_WORK_UNITS', env)

    def test_legacy_defaults(self):
        env = {'RF_PROFILE': 'legacy'}
        apply_rf_profile(env)
        self.assertEqual(EngineConfig.from_env(env).mode, 'legacy')
        self.assertEqual(env['RF_PROPAGATION_MODEL'], 'crc_p1812')
        for key in ('RF_CRC_NATIVE_AREA', 'RF_CRC_NATIVE_GRID', 'RF_CRC_NATIVE_STRESS',
                    'RF_CRC_SITE_AREA', 'RF_CRC_SITE_FAST_AREA', 'RF_CRC_SITE_STRESS'):
            self.assertEqual(env[key], '0')

    def test_explicit_overrides(self):
        env = {'RF_PROFILE': 'native', 'RF_CRC_SITE_AREA': '0', 'RF_NUMERIC_ENGINE': 'python'}
        apply_rf_profile(env)
        self.assertEqual(env['RF_CRC_SITE_AREA'], '0')
        self.assertEqual(env['RF_NUMERIC_ENGINE'], 'python')
        with self.assertRaises(ValueError):
            EngineConfig.from_env(env)

    def test_invalid_profile(self):
        env = {'RF_PROFILE': 'typo'}
        with self.assertRaises(ValueError):
            apply_rf_profile(env)
        self.assertEqual(env, {'RF_PROFILE': 'typo'})
