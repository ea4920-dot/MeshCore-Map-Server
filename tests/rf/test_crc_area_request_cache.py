import unittest
from unittest.mock import patch, Mock
from contextlib import contextmanager
from types import SimpleNamespace
from rf.crc_engine_config import native_area_request_scope, prepare_native_area, _request_areas


class NativeAreaRequestCacheTests(unittest.TestCase):
    def test_reuse_height_key_and_cleanup(self):
        points = [(51., -2.), (51., -1.), (52., -2.), (52., -1.)]
        engine = Mock()
        engine._area_on_simulation.return_value = SimpleNamespace(status=0, rows=[(*p, SimpleNamespace(status=0, loss_db=120.)) for p in points])
        @contextmanager
        def sim(*args):
            yield engine, object()
        budget = Mock(remaining=1000000)
        env = dict(RF_CRC_ENGINE='full', RF_CRC_NATIVE_AREA='1', RF_PROPAGATION_MODEL='crc_p1812', RF_CRC_TERRAIN_DIR='/terrain')
        with patch.dict('os.environ', env), patch('rf.crc_engine_config._path_simulation', sim):
            def run(height):
                return prepare_native_area((51.5,-1.5), height, 2, 869.618, points, budget, None)
            with native_area_request_scope():
                first = run(12)
                self.assertIsNotNone(first)
                self.assertIs(first, run(12))
                self.assertIsNot(first, run(15))
                self.assertEqual(engine._area_on_simulation.call_count, 2)
                self.assertEqual(budget.charge.call_count, 2)
                for h in range(20, 30):
                    run(h)
                self.assertEqual(len(_request_areas.get()), 8)
            self.assertIsNone(_request_areas.get())
            with native_area_request_scope():
                self.assertIsNot(first, run(12))

    def test_scope_cleanup_on_error(self):
        with patch.dict('os.environ', {'RF_CRC_ENGINE':'full'}):
            with self.assertRaises(RuntimeError):
                with native_area_request_scope():
                    raise RuntimeError('test')
            self.assertIsNone(_request_areas.get())
