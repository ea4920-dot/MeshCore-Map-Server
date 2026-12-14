import unittest
from contextlib import contextmanager
from unittest.mock import patch
from rf.crc_engine_config import native_assessment_scope, _path_simulation, EngineConfig

class NativeScopeTests(unittest.TestCase):
    def test_reuse_and_release_on_change_and_exception(self):
        events = []
        @contextmanager
        def fake(config, first, ht, hr, frequency):
            events.append('open')
            try:
                yield object()
            finally:
                events.append('close')
        args = (EngineConfig(), (51., -1.), 12, 2, 869.618)
        with patch.dict('os.environ', {'RF_CRC_ENGINE': 'full'}), patch('rf.crc_engine_config._locked_simulation', fake):
            with self.assertRaisesRegex(RuntimeError, 'test'):
                with native_assessment_scope():
                    with _path_simulation(*args) as first: pass
                    with _path_simulation(*args) as second: pass
                    self.assertIs(first, second)
                    with _path_simulation(*args[:-1], 868.) as third: pass
                    self.assertIsNot(first, third)
                    raise RuntimeError('test')
            self.assertEqual(events, ['open', 'close', 'open', 'close'])

    def test_legacy_scope_does_not_reuse(self):
        events = []
        @contextmanager
        def fake(*args):
            events.append('open')
            yield object()
        args = (EngineConfig(), (51., -1.), 12, 2, 869.618)
        with patch.dict('os.environ', {'RF_CRC_ENGINE': 'legacy'}), patch('rf.crc_engine_config._locked_simulation', fake):
            with native_assessment_scope():
                with _path_simulation(*args): pass
                with _path_simulation(*args): pass
        self.assertEqual(events, ['open', 'open'])
