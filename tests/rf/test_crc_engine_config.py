import unittest
from unittest.mock import patch, MagicMock
from types import SimpleNamespace
from rf.crc_engine_config import EngineConfig, configure_app


class EngineConfigTests(unittest.TestCase):
    def test_default_does_not_load_native(self):
        app = SimpleNamespace(extensions={})
        with patch('rf.crc_engine_config.FullCRC') as native:
            self.assertEqual(configure_app(app, {}).mode, 'legacy')
            native.assert_not_called()
        self.assertIsNone(app.extensions['crc_full_validation'])

    def test_live_mode_requires_crc_model(self):
        with self.assertRaises(ValueError):
            EngineConfig.from_env({'RF_CRC_ENGINE': 'full'})

    def test_missing_directory(self):
        with self.assertRaises(ValueError):
            EngineConfig.from_env({'RF_CRC_ENGINE': 'full-validation'})

    def test_invalid_step(self):
        for value in ('nan', 'inf', '0', '101', 'bad'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                EngineConfig.from_env({'RF_CRC_ENGINE': 'full-validation', 'RF_CRC_TERRAIN_DIR': '/terrain', 'RF_CRC_TERRAIN_STEP_M': value})

    def test_initialisation_and_cleanup(self):
        app = SimpleNamespace(extensions={})
        with patch('rf.crc_engine_config.FullCRC') as native:
            configure_app(app, {'RF_CRC_ENGINE': 'full-validation', 'RF_CRC_TERRAIN_DIR': '/terrain'})
            engine = native.return_value
            engine._simulation.return_value.__enter__.assert_called_once()
            engine._simulation.return_value.__exit__.assert_called_once()
            self.assertIs(app.extensions['crc_full_validation'], engine)

    def test_no_silent_fallback(self):
        with patch('rf.crc_engine_config.FullCRC', side_effect=RuntimeError('native unavailable')):
            with self.assertRaisesRegex(RuntimeError, 'native unavailable'):
                configure_app(SimpleNamespace(extensions={}), {'RF_CRC_ENGINE': 'full-validation', 'RF_CRC_TERRAIN_DIR': '/terrain'})

    def test_live_mode(self):
        config = EngineConfig.from_env({'RF_CRC_ENGINE': 'full', 'RF_PROPAGATION_MODEL': 'crc_p1812', 'RF_CRC_TERRAIN_DIR': '/terrain'})
        self.assertEqual(config.mode, 'full')
