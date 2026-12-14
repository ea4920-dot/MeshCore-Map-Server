"""Stage 5: explicit opt-in native point routing."""
from dataclasses import dataclass
from pathlib import Path
import os
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar

# Shared reporting metadata; these are model assumptions, not measured conditions.
CRC_MODEL_ASSUMPTIONS = (
    "CRC-Covlib P.1812-7; inland terrain only; 50% time/location; "
    "assumed DN=40, N0=320; terrain-only; configured minimum reliability "
    "reserve; endpoint losses may include residual calibration.",
)


def crc_model_metadata(env=None):
    """Describe configured CRC policy, not proof of a completed calculation."""
    env = os.environ if env is None else env
    if env.get("RF_PROPAGATION_MODEL") != "crc_p1812":
        return None
    mode = env.get("RF_CRC_ENGINE", "legacy")
    if mode not in ("legacy", "full", "full-validation"):
        raise ValueError("Invalid CRC engine mode")
    reserve = float(env.get("RF_CRC_MIN_MARGIN_DB", "10"))
    if not 0 <= reserve <= 40:
        raise ValueError("RF_CRC_MIN_MARGIN_DB must be between 0 and 40")
    return {
        "propagation_model": "crc_p1812",
        "standard": "ITU-R P.1812-7",
        "implementation": "CRC-Covlib",
        "configured_engine": mode,
        "terrain_only": True,
        "time_percentage": 50,
        "location_percentage": 50,
        "assumed_dn": 40,
        "assumed_n0": 320,
        "configured_minimum_reliability_reserve_db": reserve,
        "calibration": "conditional_on_available_evidence",
        "verified_connectivity": False,
    }


# Deployment presets expand once, before application modules are imported.
# Explicit environment values always win; absent/custom profiles change nothing.
_COMMON_PROFILE = {
    "RF_PROPAGATION_MODEL": "crc_p1812",
    "RF_CRC_NATIVE_AREA": "0",
    "RF_CRC_TERRAIN_STEP_M": "50",
    "RF_C3_NETWORK_AWARE": "1",
    "RF_C3_WORKERS": "1",
    "RF_C3_PROFILE_CACHE": "1",
    "RF_NUMERIC_ENGINE": "rust",
    "RF_NATIVE_GEOMETRY": "1",
    "RF_GEOMETRY_SIMD": "0",
}
_PROFILE_DEFAULTS = {
    "native": dict(_COMMON_PROFILE, RF_CRC_ENGINE="full",
                   RF_CRC_NATIVE_GRID="1", RF_CRC_NATIVE_STRESS="1",
                   RF_CRC_SITE_AREA="1", RF_CRC_SITE_FAST_AREA="1",
                   RF_CRC_SITE_STRESS="1"),
    "legacy": dict(_COMMON_PROFILE, RF_CRC_ENGINE="legacy",
                   RF_CRC_NATIVE_GRID="0", RF_CRC_NATIVE_STRESS="0",
                   RF_CRC_SITE_AREA="0", RF_CRC_SITE_FAST_AREA="0",
                   RF_CRC_SITE_STRESS="0"),
}


def apply_rf_profile(env=None):
    """Expand deployment defaults, never overwrite explicit settings."""
    env = os.environ if env is None else env
    profile = env.get("RF_PROFILE", "custom")
    if profile == "custom":
        return profile
    if profile not in _PROFILE_DEFAULTS:
        raise ValueError("RF_PROFILE must be native, legacy or custom")
    for key, value in _PROFILE_DEFAULTS[profile].items():
        env.setdefault(key, value)
    return profile


_native_scope = ContextVar("native_scope", default=None)


_site_area = ContextVar("site_area", default=False)


def native_area_enabled():
    return _site_area.get() or os.environ.get("RF_CRC_NATIVE_AREA") == "1"


def native_grid_enabled():
    return _site_area.get() or os.environ.get("RF_CRC_NATIVE_GRID") == "1"


def site_work_budget(legacy_maximum):
    """Explicit experimental allowance, only for the two site endpoints."""
    from rf.coverage_screening import create_terrain_work_budget, MAX_NATIVE_SITE_WORK_UNITS
    enabled = (os.environ.get('RF_CRC_ENGINE') == 'full' and
               os.environ.get('RF_PROPAGATION_MODEL') == 'crc_p1812' and
               os.environ.get('RF_CRC_SITE_STRESS') == '1')
    return create_terrain_work_budget(
        maximum=MAX_NATIVE_SITE_WORK_UNITS if enabled else legacy_maximum,
        native_site=enabled)


@contextmanager
def native_site_scope():
    enabled = (os.environ.get("RF_CRC_ENGINE") == "full" and
               os.environ.get("RF_PROPAGATION_MODEL") == "crc_p1812" and
               os.environ.get("RF_CRC_SITE_AREA") == "1")
    if not enabled:
        yield
        return
    token = _site_area.set(True)
    try:
        with native_assessment_scope(), native_area_request_scope():
            yield
    finally:
        _site_area.reset(token)


@contextmanager
def native_assessment_scope():
    """Reuse at most one simulation per assessment, never across requests."""
    if os.environ.get("RF_CRC_ENGINE") != "full" or _native_scope.get() is not None:
        yield
        return
    with ExitStack() as stack:
        state = {"key": None, "sim": None, "session": None}
        stack.callback(_close_native_session, state)
        token = _native_scope.set(state)
        try:
            yield
        finally:
            _native_scope.reset(token)


def _close_native_session(state):
    """Clear ownership before releasing resources, even if release raises."""
    session = state["session"]
    state.update(key=None, sim=None, session=None)
    if session is not None:
        session.close()


@contextmanager
def _locked_simulation(config, first, ht, hr, frequency):
    import fcntl
    with open("/tmp/meshcore-crc-point.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield None
            return
        try:
            engine = FullCRC(config.terrain, config.step_m)
            with engine._simulation(first, ht, hr, frequency) as sim:
                yield engine, sim
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


@contextmanager
def _path_simulation(config, first, ht, hr, frequency):
    state = _native_scope.get()
    if state is None:
        with _locked_simulation(config, first, ht, hr, frequency) as pair:
            yield pair
        return
    key = (config, tuple(first), ht, hr, frequency)
    if state["key"] != key or state["sim"] is None:
        _close_native_session(state)
        session = ExitStack()
        try:
            pair = session.enter_context(_locked_simulation(config, first, ht, hr, frequency))
        except BaseException:
            session.close()
            raise
        if pair is None:
            session.close()
            yield None
            return
        state.update(key=key, sim=pair, session=session)
    yield state["sim"]

from rf.crc_full_adapter import FullCRC


@dataclass(frozen=True)
class EngineConfig:
    mode: str = 'legacy'
    terrain: Path | None = None
    step_m: float = 50.0

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        mode = env.get('RF_CRC_ENGINE', 'legacy')
        if mode not in ('legacy', 'full-validation', 'full'):
            raise ValueError('RF_CRC_ENGINE must be legacy, full-validation or full')
        if mode == 'legacy':
            return cls()
        if mode == 'full' and env.get('RF_PROPAGATION_MODEL') != 'crc_p1812':
            raise ValueError('full requires RF_PROPAGATION_MODEL=crc_p1812')
        terrain = env.get('RF_CRC_TERRAIN_DIR')
        if not terrain:
            raise ValueError('RF_CRC_TERRAIN_DIR is required in native modes')
        step = float(env.get('RF_CRC_TERRAIN_STEP_M', '50'))
        if not 10 <= step <= 100:
            raise ValueError('RF_CRC_TERRAIN_STEP_M must be between 10 and 100')
        return cls(mode, Path(terrain).resolve(), step)

    def initialise(self):
        """Fail explicitly on missing native library or invalid configuration."""
        if self.mode == 'legacy':
            return None
        engine = FullCRC(self.terrain, self.step_m)
        # Configure and release a simulation; no invented terrain coverage probe.
        with engine._simulation((51.56692, -1.77841), 12, 2, 869.618):
            pass
        return engine


def configure_app(app, env=None):
    config = EngineConfig.from_env(env)
    engine = config.initialise()
    app.extensions['crc_engine_config'] = config
    app.extensions['crc_full_validation'] = engine
    return config


def site_cached_coverage_loss(first, second, ht, hr, frequency, budget, deadline):
    """Return only a validated, already-paid area loss in the site scope."""
    import math
    from rf.crc_full_adapter import _distance
    if not (_site_area.get() and os.environ.get('RF_CRC_SITE_FAST_AREA') == '1'
            and os.environ.get('RF_CRC_ENGINE') == 'full'
            and os.environ.get('RF_PROPAGATION_MODEL') == 'crc_p1812'):
        return None
    cached = _area_losses.get()
    if cached is None or frequency is None or not 250 <= _distance(first, second) <= 200000:
        return None
    key = (EngineConfig.from_env(), tuple(first), ht, hr, frequency)
    if cached[0] != key or not budget.check_deadline(deadline):
        return None
    result = cached[1].get(tuple(second))
    if (result is None or result.status != 0 or result.loss_db is None
            or not math.isfinite(result.loss_db) or result.loss_db <= 0):
        return None
    return result.loss_db


def native_point_profile(first, second, ht, hr, frequency, budget, deadline):
    """Bound native work; return loss and native profile, or explicit unknown."""
    import math
    from rf.crc_full_adapter import _distance
    config = EngineConfig.from_env()
    distance = _distance(first, second)
    if not (250 <= distance <= 200000 and 1 <= ht <= 3000 and
            1 <= hr <= 3000 and 30 <= frequency <= 6000):
        budget.mark_unassessed('crc_profile_outside_supported_range')
        return None
    cached = _area_losses.get()
    key = (config, tuple(first), ht, hr, frequency)
    result = cached[1].get(tuple(second)) if cached is not None and cached[0] == key else None
    # Area prefetch already paid for propagation (including missing-data checks).
    # Charge only the remaining terrain profile, if needed.
    units = math.ceil(distance / config.step_m) + 3
    if not budget.check_deadline(deadline) or not budget.charge(
            2 * units if result is None else units if result.loss_db is not None else 0):
        return None
    # A cached invalid area path already has a definitive native status.
    # Do not acquire a simulation or read terrain merely to report it.
    if result is not None and result.loss_db is None:
        budget.mark_unavailable('native_terrain_missing') if result.status >= 0 and result.status & 3 else budget.mark_unassessed('native_path_invalid')
        return None
    with _path_simulation(config, first, ht, hr, frequency) as pair:
        if pair is None:
            budget.mark_unassessed('native_rf_busy')
            return None
        engine, sim = pair
        if result is None:
            result = engine._point(sim, first, second)
        if result.loss_db is None:
            budget.mark_unavailable('native_terrain_missing') if result.status >= 0 and result.status & 3 else budget.mark_unassessed('native_path_invalid')
            return None
        if not budget.check_deadline(deadline):
            return None
        elevations = sim.GetTerrainElevationProfile(*second)
        if len(elevations) < 3 or not all(math.isfinite(v) for v in elevations):
            budget.mark_unassessed('native_profile_invalid')
            return None
        if not budget.check_deadline(deadline):
            return None
        return result.loss_db, elevations


_request_areas = ContextVar("native_request_areas", default=None)


@contextmanager
def native_area_request_scope():
    """Bound successful raw area reuse across candidate heights, not requests."""
    if _request_areas.get() is not None or os.environ.get("RF_CRC_ENGINE") != "full":
        yield
        return
    from collections import OrderedDict
    token = _request_areas.set(OrderedDict())
    try:
        yield
    finally:
        _request_areas.reset(token)


_area_losses = ContextVar("native_area_losses", default=None)


def exact_regular_grid(points):
    """Only accept complete rectangular lat/lon grids, never snap samples."""
    import math
    points = tuple(map(tuple, points))
    if not 4 <= len(points) <= 1000 or any(len(p) != 2 or not all(math.isfinite(v) for v in p) for p in points):
        return None
    ys = sorted({p[0] for p in points})
    xs = sorted({p[1] for p in points})
    if len(xs) < 2 or len(ys) < 2 or len(xs)*len(ys) != len(points) or len(set(points)) != len(points):
        return None
    for axis in (xs, ys):
        step = (axis[-1]-axis[0])/(len(axis)-1)
        if any(abs(v-(axis[0]+i*step)) > 1e-10 for i,v in enumerate(axis)):
            return None
    return (ys[0], xs[0], ys[-1], xs[-1]), len(xs), len(ys), tuple((y,x) for y in ys for x in xs)


_area_rejection = ContextVar("native_area_rejection", default=None)

def native_area_rejection_reason():
    return _area_rejection.get()


def prepare_native_area(first, ht, hr, frequency, points, budget, deadline):
    """Opt-in bounded area prefetch. Irregular grids use native point routing."""
    import math
    def reject(reason):
        _area_rejection.set(reason)
        return None
    _area_rejection.set(None)
    from rf.crc_full_adapter import _distance
    if os.environ.get('RF_CRC_ENGINE') != 'full' or not native_area_enabled():
        return reject("disabled")
    grid = exact_regular_grid(points)
    if grid is None:
        return reject("incompatible_grid")
    bounds, nx, ny, ordered = grid
    config = EngineConfig.from_env()
    cache = _request_areas.get()
    cache_key = (config, tuple(first), ht, hr, frequency, ordered)
    if not budget.check_deadline(deadline):
        return reject("deadline")
    if cache is not None and cache_key in cache:
        cache.move_to_end(cache_key)
        return cache[cache_key]
    distances = [_distance(first, p) for p in ordered]
    if max(distances) > 200000 or not (1 <= ht <= 3000 and 1 <= hr <= 3000 and 30 <= frequency <= 6000):
        return reject("unsupported_rf_parameters")
    # Reserve worst-case area + individual missing-data checks; point diagnostics
    # retain their existing separate charge. Do not consume budget on rejection.
    cost = sum(2*(math.ceil(d/config.step_m)+3) for d in distances)
    if cost + cost//2 > budget.remaining or not budget.check_deadline(deadline):
        return reject("insufficient_budget_or_deadline")
    with _path_simulation(config, first, ht, hr, frequency) as pair:
        if pair is None or not budget.check_deadline(deadline):
            return reject("busy_or_deadline")
        if not budget.charge(cost):
            return reject("charge_rejected")
        engine, sim = pair
        area = engine._area_on_simulation(sim, first, bounds, nx, ny)
    if not budget.check_deadline(deadline) or len(area.rows) != len(ordered):
        return reject("deadline_or_row_count")
    if any(abs(lat-p[0]) > 1e-10 or abs(lon-p[1]) > 1e-10 for (lat,lon,_),p in zip(area.rows,ordered)):
        return reject("coordinate_mismatch")
    result = (config, tuple(first), ht, hr, frequency), {p:r for p,(_,_,r) in zip(ordered,area.rows)}
    # Only retain complete, finite areas; do not persist transient or ambiguous failures.
    if cache is not None and area.status == 0 and all(
            r.status == 0 and r.loss_db is not None and math.isfinite(r.loss_db)
            for r in result[1].values()):
        cache[cache_key] = result
        if len(cache) > 8:
            cache.popitem(last=False)
    return result


@contextmanager
def native_area_results(results):
    token = _area_losses.set(results)
    try:
        yield
    finally:
        _area_losses.reset(token)
