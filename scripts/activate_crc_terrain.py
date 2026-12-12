"""Activate immutable terrain generations before any application workers start."""
import json
import os
from pathlib import Path
import shutil
import tempfile
from prepare_crc_startup import prepare


def prune_generations(base, active, previous):
    """Only remove managed, inactive generation directories after publication."""
    if base.is_symlink() or active.parent != base or active.is_symlink():
        return
    keep = {active.name}
    if previous is not None:
        keep.add(previous.name)
    for candidate in base.iterdir():
        if (candidate.name in keep or not candidate.name.startswith('generation-')
                or candidate.is_symlink() or not candidate.is_dir()):
            continue
        if not (candidate / 'original').is_dir() or not (candidate / 'prepared' / 'manifest.json').is_file():
            continue
        try:
            shutil.rmtree(candidate)
        except OSError as exc:
            print('Terrain retention cleanup failed:', exc, flush=True)


def activate(env):
    data = Path(env['DATA_DIR']).resolve()
    original = Path(env['DEM_DATA_DIR']).resolve()
    prepared = Path(env['RF_CRC_TERRAIN_DIR']).resolve()
    pointer = data / 'terrain-active.json'
    pending = data / 'terrain-pending' / 'uploaded-terrain.tif'
    previous = None
    if pointer.exists():
        record = json.loads(pointer.read_text())
        generation = data / 'terrain-generations' / record['generation']
        previous = generation
        original, prepared = generation / 'original', generation / 'prepared'
        prepare(original, prepared)
    if pending.is_file():
        base = data / 'terrain-generations'
        base.mkdir(exist_ok=True)
        generation = Path(tempfile.mkdtemp(prefix='generation-', dir=base))
        try:
            (generation / 'original').mkdir()
            shutil.copyfile(pending, generation / 'original' / pending.name)
            prepare(generation / 'original', generation / 'prepared')
            # Publish both directories together through one atomic pointer.
            tmp = pointer.with_suffix('.tmp')
            tmp.write_text(json.dumps({'generation': generation.name}))
            os.replace(tmp, pointer)
        except Exception as exc:
            shutil.rmtree(generation)
            print('Pending terrain activation failed:', exc, flush=True)
        else:
            original, prepared = generation / 'original', generation / 'prepared'
            pending.unlink()
            prune_generations(base, generation, previous)
    if original.is_dir() and any(p.suffix.lower() in ('.tif', '.tiff') for p in original.iterdir() if p.is_file()):
        prepare(original, prepared)
        env.update(DEM_DATA_DIR=str(original), RF_CRC_TERRAIN_DIR=str(prepared))
        env.pop('RF_CRC_BOOTSTRAP', None)
    else:
        # Allow authenticated first upload, but never present fallback RF as native.
        env.update(RF_CRC_BOOTSTRAP='1', RF_CRC_ENGINE='legacy', RF_PROPAGATION_MODEL='strict')
    return env


if __name__ == '__main__':
    env = activate(dict(os.environ))
    env['RF_CRC_STARTUP_DONE'] = '1'
    os.execve('/bin/sh', ['sh', '/app/scripts/start_server.sh'], env)
