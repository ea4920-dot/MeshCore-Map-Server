"""Predicted signal grid around one proposed repeater, using native P.1812."""
from array import array
from base64 import b64encode
import math
from statistics import median
import time

RADIUS_KM = 30.0
GRID_SIZES = (181, 141, 101, 61)
TARGET_SECONDS = 7.0
MIN_MODEL_DISTANCE_M = 250.0
RECEIVER_HEIGHT_M = 2
CIRCLE_MARGIN = 1.05
MISSING = -32768            # terrain unavailable, or outside the circle
SENSITIVITY_DBM = -125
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


def signal_grid(loss_at, lat, lon, fixed_gain_db, frequency_mhz, deadline,
                *, radius_km=RADIUS_KM, clock=time.monotonic):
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
        return signal_grid(loss_at, lat, lon, fixed_gain_db, frequency_mhz, deadline)


def survey_correction(calibration):
    """Typical extra loss seen in real drives, or None without enough evidence."""
    losses = [item['excess_loss_db'] for item in calibration.values()
              if item.get('status') == 'estimated']
    return dict(excess_loss_db=round(median(losses), 1) if losses else None,
                repeater_count=len(losses))


def encode(grid):
    """JSON-safe copy; values become base64 little-endian int16 tenths of dBm."""
    import sys
    values = array('h', grid['values'])
    if sys.byteorder == 'big':
        values.byteswap()
    return dict(grid, values=b64encode(values.tobytes()).decode('ascii'),
                missing_value=MISSING, sensitivity_dbm=SENSITIVITY_DBM)
