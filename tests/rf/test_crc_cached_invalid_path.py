import unittest
from unittest.mock import Mock, patch

from rf.crc_engine_config import EngineConfig, native_area_results, native_point_profile
from rf.crc_full_adapter import PathResult


class CachedInvalidPathTests(unittest.TestCase):
    def test_cached_invalid_paths_do_not_open_simulation(self):
        first, second = (51.5, -1.8), (51.51, -1.8)
        env = dict(RF_CRC_ENGINE='full', RF_PROPAGATION_MODEL='crc_p1812',
                   RF_CRC_TERRAIN_DIR='/terrain')
        with patch.dict('os.environ', env):
            key = (EngineConfig.from_env(), first, 12, 2, 869.618)
            for status in (2, -2):
                with self.subTest(status=status), native_area_results(
                    (key, {second: PathResult(None, status)})
                ), patch('rf.crc_engine_config._path_simulation') as simulation:
                    budget = Mock()
                    self.assertIsNone(native_point_profile(first, second, 12, 2,
                                                           869.618, budget, None))
                    simulation.assert_not_called()
                    budget.charge.assert_called_once_with(0)
                    if status == 2:
                        budget.mark_unavailable.assert_called_once_with('native_terrain_missing')
                    else:
                        budget.mark_unassessed.assert_called_once_with('native_path_invalid')

    def test_deadline_still_checked(self):
        first, second = (51.5, -1.8), (51.51, -1.8)
        env = dict(RF_CRC_ENGINE='full', RF_PROPAGATION_MODEL='crc_p1812',
                   RF_CRC_TERRAIN_DIR='/terrain')
        with patch.dict('os.environ', env):
            key = (EngineConfig.from_env(), first, 12, 2, 869.618)
            with native_area_results((key, {second: PathResult(None, 2)})), patch('rf.crc_engine_config._path_simulation') as simulation:
                budget = Mock()
                budget.check_deadline.return_value = False
                self.assertIsNone(native_point_profile(first, second, 12, 2, 869.618, budget, 0))
                simulation.assert_not_called()
                budget.charge.assert_not_called()
                budget.mark_unavailable.assert_not_called()
