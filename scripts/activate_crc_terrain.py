"""Activate immutable terrain generations before any application workers start.

Run once at container start and again by ``start_server.sh`` whenever a new
terrain upload is staged, so uploads activate without a manual restart.
A failed preparation never stops the container: the previous terrain stays
active, or the server starts in bootstrap mode with RF assessment disabled.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prepare_crc_startup import prepare  # noqa: E402

# Variables this script rewrites. Their operator-supplied values are kept in
# RF_CRC_ORIGINAL_ENV so that re-activation starts from the same configuration.
MANAGED_KEYS = ('DEM_DATA_DIR', 'RF_CRC_TERRAIN_DIR', 'RF_CRC_ENGINE',
                'RF_PROPAGATION_MODEL', 'RF_CRC_BOOTSTRAP')
ORIGINAL_ENV = 'RF_CRC_ORIGINAL_ENV'
STATUS_FILE = 'terrain-activation-status.json'
FAILED_UPLOAD = 'failed-uploaded-terrain.tif'


def restore_original_environment(env):
    """Undo earlier activation changes, or record the original values once."""
    saved = env.get(ORIGINAL_ENV)
    if saved is None:
        env[ORIGINAL_ENV] = json.dumps({k: env.get(k) for k in MANAGED_KEYS})
        return env
    for key, value in json.loads(saved).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


def write_status(data, **status):
    status['updated_at'] = datetime.now(timezone.utc).isoformat()
    path = data / STATUS_FILE
    tmp = path.with_suffix('.tmp')
    try:
        tmp.write_text(json.dumps(status, sort_keys=True))
        os.replace(tmp, path)
    except OSError as exc:
        print('Terrain activation status could not be written:', exc, flush=True)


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


def _has_geotiff(directory):
    return directory.is_dir() and any(
        p.suffix.lower() in ('.tif', '.tiff') for p in directory.iterdir() if p.is_file())


def activate(env):
    data = Path(env['DATA_DIR']).resolve()
    original = Path(env['DEM_DATA_DIR']).resolve()
    prepared = Path(env['RF_CRC_TERRAIN_DIR']).resolve()
    pointer = data / 'terrain-active.json'
    pending = data / 'terrain-pending' / 'uploaded-terrain.tif'
    previous = None
    generation_name = None
    upload_error = None
    if pointer.exists():
        try:
            record = json.loads(pointer.read_text())
            generation = data / 'terrain-generations' / record['generation']
            previous = generation
            generation_name = generation.name
            original, prepared = generation / 'original', generation / 'prepared'
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print('Active terrain record unreadable:', exc, flush=True)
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
            shutil.rmtree(generation, ignore_errors=True)
            upload_error = str(exc) or type(exc).__name__
            print('Pending terrain activation failed:', upload_error, flush=True)
            # Move the rejected upload aside so it is not retried forever.
            try:
                os.replace(pending, pending.with_name(FAILED_UPLOAD))
            except OSError as move_error:
                print('Failed terrain upload could not be moved aside:', move_error, flush=True)
        else:
            original, prepared = generation / 'original', generation / 'prepared'
            generation_name = generation.name
            pending.unlink()
            pending.with_name(FAILED_UPLOAD).unlink(missing_ok=True)
            prune_generations(base, generation, previous)
    terrain_error = None
    if _has_geotiff(original):
        try:
            prepare(original, prepared)
        except Exception as exc:
            terrain_error = str(exc) or type(exc).__name__
            print('Terrain preparation failed; RF assessment disabled:', terrain_error, flush=True)
        else:
            env.update(DEM_DATA_DIR=str(original), RF_CRC_TERRAIN_DIR=str(prepared))
            env.pop('RF_CRC_BOOTSTRAP', None)
            write_status(data, state='active', generation=generation_name,
                         upload_error=upload_error)
            return env
    # Allow authenticated first upload, but never present fallback RF as native.
    env.update(RF_CRC_BOOTSTRAP='1', RF_CRC_ENGINE='legacy', RF_PROPAGATION_MODEL='strict')
    write_status(data, state='failed' if terrain_error else 'awaiting_terrain',
                 generation=None, upload_error=upload_error, terrain_error=terrain_error)
    return env


if __name__ == '__main__':
    env = activate(restore_original_environment(dict(os.environ)))
    env['RF_CRC_STARTUP_DONE'] = '1'
    script = Path(__file__).resolve().parent / 'start_server.sh'
    os.execve('/bin/sh', ['sh', str(script)], env)
