import unittest
from contextlib import contextmanager
from unittest.mock import patch

import rf.crc_engine_config as config


class NativeResourceLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict('os.environ', {'RF_CRC_ENGINE': 'full'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.cfg = config.EngineConfig()

    def path(self, height=12):
        return config._path_simulation(self.cfg, (51.5, -1.8), height, 2, 869.618)

    def test_reuse_switch_and_nested_scope(self):
        events = []
        @contextmanager
        def acquire(*args):
            events.append(('open', args[2]))
            try:
                yield object()
            finally:
                events.append(('close', args[2]))
        with patch.object(config, '_locked_simulation', acquire):
            with config.native_assessment_scope():
                with self.path() as first:
                    pass
                with config.native_assessment_scope(), self.path() as second:
                    self.assertIs(first, second)
                with self.path(15):
                    pass
            self.assertIsNone(config._native_scope.get())
        self.assertEqual(events, [('open', 12), ('close', 12), ('open', 15), ('close', 15)])

    def test_busy_session_released_and_retried(self):
        events = []
        @contextmanager
        def acquire(*args):
            events.append('open')
            try:
                yield None if len(events) == 1 else object()
            finally:
                events.append('close')
        with patch.object(config, '_locked_simulation', acquire), config.native_assessment_scope():
            with self.path() as pair:
                self.assertIsNone(pair)
            self.assertEqual(events, ['open', 'close'])
            with self.path() as pair:
                self.assertIsNotNone(pair)
        self.assertEqual(events, ['open', 'close', 'open', 'close'])

    def test_release_failure_clears_ownership(self):
        events = []
        @contextmanager
        def acquire(*args):
            try:
                yield object()
            finally:
                events.append('close')
                raise RuntimeError('release failure')
        with patch.object(config, '_locked_simulation', acquire):
            with self.assertRaisesRegex(RuntimeError, 'release failure'):
                with config.native_assessment_scope():
                    with self.path():
                        pass
                    with self.path(15):
                        pass
        self.assertEqual(events, ['close'])
        self.assertIsNone(config._native_scope.get())

    def test_request_exception_releases_session(self):
        events = []
        @contextmanager
        def acquire(*args):
            try:
                yield object()
            finally:
                events.append('close')
        with patch.object(config, '_locked_simulation', acquire):
            with self.assertRaisesRegex(ValueError, 'request failure'):
                with config.native_assessment_scope(), self.path():
                    raise ValueError('request failure')
        self.assertEqual(events, ['close'])
        self.assertIsNone(config._native_scope.get())
