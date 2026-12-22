"""Predicted signal grid around one proposed repeater, using native P.1812."""
from array import array
from base64 import b64encode
import math
from statistics import median
import time

MIN_RADIUS_KM = 15
MAX_RADIUS_KM = 80
RADIUS_STEP_KM = 5
REACH_BEARINGS = 72
GRID_SIZES = (241, 201, 161, 121, 81)
TARGET_SECONDS = 5.0
MIN_MODEL_DISTANCE_M = 250.0
RECEIVER_HEIGHT_M = 2
CIRCLE_MARGIN = 1.05
MISSING = -32768            # terrain unavailable, or outside the circle
SENSITIVITY_DBM = -125
EVIDENCE_REPEATERS = 30
EVIDENCE_PATHS = 300
EXISTING_HEIGHT_M = 10
MAX_EXTRA_LOSS_DB = 45.0
_KM_PER_DEGREE = 111.195


class HeatmapUnavailable(RuntimeError):
    """The grid could not be completed; never return a part-filled map."""


def _free_space_db(distance_m, frequency_mhz):
    return 20*math.log10(max(distance_m, 20)/1000) + 20*math.log10(frequency_mhz) + 32.45


def _choose_size(seconds_per_point):
    """Largest grid whose circle of points fits the time target."""
    for size in GRID_SIZES:
        if seconds_per_point * size * size * math.pi / 4 <= TARGET_SECONDS:
            return size
    return GRID_SIZES[-1]


def find_reach(loss_at, lat, lon, fixed_gain_db):
    """Radius that contains all usable signal, ignoring a single stray sample."""
    east_scale = math.cos(math.radians(lat))
    for radius in range(MAX_RADIUS_KM, MIN_RADIUS_KM, -RADIUS_STEP_KM):
        usable = 0
        for step in range(REACH_BEARINGS):
            angle = 2*math.pi*step/REACH_BEARINGS
            loss = loss_at(lat + radius*math.cos(angle)/_KM_PER_DEGREE,
                           lon + radius*math.sin(angle)/_KM_PER_DEGREE/east_scale)
            usable += (loss is not None and math.isfinite(loss) and loss > 0
                       and fixed_gain_db - loss >= SENSITIVITY_DBM)
            if usable >= 2:
                return min(MAX_RADIUS_KM, radius + RADIUS_STEP_KM)
    return MIN_RADIUS_KM


def signal_grid(loss_at, lat, lon, fixed_gain_db, frequency_mhz, deadline,
                *, radius_km=30, clock=time.monotonic):
    """Fill a north-to-south grid of received dBm in tenths.

    loss_at(lat, lon) returns path loss in dB, or None where terrain is missing.
    """
    dy = radius_km / _KM_PER_DEGREE
    dx = dy / math.cos(math.radians(lat))

    def value(north, east):
        # Slightly past the circle, so the page can trim a clean edge.
        if math.hypot(north, east) > CIRCLE_MARGIN:
            return MISSING
        distance_m = math.hypot(north, east) * radius_km * 1000
        if distance_m < MIN_MODEL_DISTANCE_M:
            loss = _free_space_db(distance_m, frequency_mhz)
        else:
            loss = loss_at(lat + north*dy, lon + east*dx)
        if loss is None or not math.isfinite(loss) or loss <= 0:
            return MISSING
        return max(-3000, min(0, round((fixed_gain_db - loss) * 10)))

    # Time a sparse sample first so slower servers get a coarser, complete map.
    probe = [(a/6, b/6) for a in range(-6, 7) for b in range(-6, 7) if 0 < math.hypot(a, b) <= 6]
    started = clock()
    for north, east in probe:
        value(north, east)
    size = _choose_size((clock() - started) / len(probe))
    half = (size - 1) / 2
    grid = array('h')
    for row in range(size):
        if clock() >= deadline:
            raise HeatmapUnavailable('Coverage map took too long; try again')
        north = 1 - row/half
        grid.extend(value(north, column/half - 1) for column in range(size))
    if grid.count(MISSING) == len(grid):
        raise HeatmapUnavailable('No terrain around this location')
    return dict(bounds=dict(south=lat-dy, north=lat+dy, west=lon-dx, east=lon+dx),
                size=size, radius_km=radius_km, values=grid)


def native_signal_grid(config, lat, lon, height_m, fixed_gain_db, frequency_mhz, deadline):
    from crc_engine_config import _locked_simulation
    with _locked_simulation(config, (lat, lon), height_m, RECEIVER_HEIGHT_M, frequency_mhz) as pair:
        if pair is None:
            raise HeatmapUnavailable('Radio engine busy; try again')
        _, simulation = pair

        def loss_at(y, x):
            loss = simulation.GenerateReceptionPointResult(y, x)
            return None if simulation.GetGenerateStatus() & 3 else loss
        radius = find_reach(loss_at, lat, lon, fixed_gain_db)
        return signal_grid(loss_at, lat, lon, fixed_gain_db, frequency_mhz, deadline, radius_km=radius)


def native_evidence_losses(config, packets, directory, matcher, frequency_mhz, deadline):
    """Modelled loss for each reception, one simulation per heard repeater."""
    from crc_engine_config import _locked_simulation
    positions = {row['public_key']: (row['lat'], row['lon']) for row in directory}
    wanted = {}
    for row in packets:
        key = matcher.classify(row.get('payload_hex'), row['lat'], row['lon'])['repeater_key']
        if key:
            wanted.setdefault(key, set()).add((row['lat'], row['lon']))
    losses = {}
    for key, places in wanted.items():
        if time.monotonic() >= deadline:
            break
        with _locked_simulation(config, positions[key], EXISTING_HEIGHT_M, RECEIVER_HEIGHT_M, frequency_mhz) as pair:
            if pair is None:
                break
            engine, simulation = pair
            for place in places:
                losses[(key, *place)] = engine._point(simulation, positions[key], place).loss_db
    return losses


def site_types(calibration, names):
    """Extra loss beyond terrain at the best and worst placed heard repeaters.

    Well-placed and in-town repeaters differ too much to share one average.
    Returns an empty mapping when there is too little evidence to separate them.
    """
    ranked = sorted(
        (min(MAX_EXTRA_LOSS_DB, max(0.0, item['raw_median_residual_db'])), key)
        for key, item in calibration.items() if item.get('status') == 'estimated')
    if len(ranked) < 3:
        return {}
    share = math.ceil(len(ranked) / 3)

    def describe(group):
        return dict(extra_loss_db=round(median(loss for loss, _ in group), 1),
                    repeaters=[names.get(key) or key[:8] for _, key in group])
    return dict(open=describe(ranked[:share]), town=describe(ranked[-share:][::-1]))


def encode(grid):
    """JSON-safe copy; values become base64 little-endian int16 tenths of dBm."""
    import sys
    values = array('h', grid['values'])
    if sys.byteorder == 'big':
        values.byteswap()
    return dict(grid, values=b64encode(values.tobytes()).decode('ascii'),
                missing_value=MISSING, sensitivity_dbm=SENSITIVITY_DBM)
