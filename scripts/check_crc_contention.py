"""Real native lock contention and retry, in one container."""
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from rf.crc_engine_config import EngineConfig, native_assessment_scope, _path_simulation


def main():
    config = EngineConfig.from_env()
    assert config.mode == 'full'
    args = (config, (51.56692, -1.77841), 12, 2, 869.618)
    held = threading.Event()
    release = threading.Event()
    def owner():
        with native_assessment_scope():
            with _path_simulation(*args) as pair:
                assert pair is not None
                held.set()
                assert release.wait(15), 'release timeout'
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(owner)
        try:
            assert held.wait(15), 'owner acquisition timeout'
            with native_assessment_scope():
                with _path_simulation(*args) as pair:
                    assert pair is None, 'lock failed to exclude contender'
                release.set()
                future.result(timeout=15)
                with _path_simulation(*args) as pair:
                    assert pair is not None, 'retry failed'
        finally:
            release.set()
    with native_assessment_scope():
        with _path_simulation(*args) as pair:
            assert pair is not None, 'final acquisition failed'
    print('Native contention, retry and final acquisition: PASS')

if __name__ == '__main__':
    main()
