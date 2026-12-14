import unittest
from unittest.mock import patch
from rf.crc_engine_config import exact_regular_grid, prepare_native_area, native_area_results, _area_losses

class NativeAreaTests(unittest.TestCase):
    def test_regular_and_irregular(self):
        points = [(51.,-2.),(51.,-1.),(52.,-2.),(52.,-1.)]
        self.assertEqual(exact_regular_grid(points)[:3], ((51.,-2.,52.,-1.),2,2))
        self.assertIsNone(exact_regular_grid(points[:-1]))
        self.assertIsNone(exact_regular_grid(points[:-1]+[(52.,-1.0001)]))
        self.assertIsNone(exact_regular_grid(points+[points[0]]))
    def test_disabled_and_scope_cleanup(self):
        with patch.dict('os.environ', {'RF_CRC_ENGINE':'legacy','RF_CRC_NATIVE_AREA':'1'}):
            self.assertIsNone(prepare_native_area(None,None,None,None,None,None,None))
        with self.assertRaises(RuntimeError):
            with native_area_results('test'):
                self.assertEqual(_area_losses.get(),'test')
                raise RuntimeError()
        self.assertIsNone(_area_losses.get())
