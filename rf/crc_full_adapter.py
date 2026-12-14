"""Full CRC engine for native point and reception-area calculations."""
from contextlib import contextmanager
from dataclasses import dataclass
import math
from pathlib import Path
from threading import BoundedSemaphore

_slots = BoundedSemaphore(1)

@dataclass(frozen=True)
class PathResult:
    loss_db: float | None
    status: int

@dataclass(frozen=True)
class AreaResult:
    status: int
    rows: tuple


def _coordinate(lat, lon):
    if not (math.isfinite(lat) and math.isfinite(lon) and abs(lat) <= 90 and abs(lon) <= 180):
        raise ValueError('Invalid coordinates')


def _distance(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    h = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 12742000*math.asin(math.sqrt(min(1, max(0, h))))


class FullCRC:
    def __init__(self, terrain, step_m=50):
        self.terrain = Path(terrain).resolve()
        if not self.terrain.is_dir() or not any(self.terrain.glob('*.tif')):
            raise ValueError('Prepared GeoTIFF directory required')
        if not 10 <= step_m <= 100:
            raise ValueError('Invalid terrain step')
        self.step_m = step_m

    @contextmanager
    def _simulation(self, tx, ht, hr, frequency):
        _coordinate(*tx)
        if not (1 <= ht <= 3000 and 1 <= hr <= 3000 and 30 <= frequency <= 6000):
            raise ValueError('Invalid RF parameters')
        if not _slots.acquire(blocking=False):
            raise RuntimeError('Native RF engine busy')
        try:
            from crc_covlib import simulation as c
            s = c.Simulation()
            try:
                s.SetPropagationModel(c.PropagationModel.ITU_R_P_1812)
                s.SetTransmitterLocation(*tx)
                s.SetTransmitterHeight(ht)
                s.SetReceiverHeightAboveGround(hr)
                s.SetTransmitterFrequency(frequency)
                s.SetTransmitterPolarization(c.Polarization.VERTICAL_POL)
                s.SetITURP1812TimePercentage(50)
                s.SetITURP1812LocationPercentage(50)
                s.SetITURP1812AverageRadioRefractivityLapseRate(40)
                s.SetITURP1812SeaLevelSurfaceRefractivity(320)
                for cat in c.P1812ClutterCategory:
                    s.SetITURP1812RepresentativeClutterHeight(cat, 0)
                source = c.TerrainElevDataSource.TERR_ELEV_GEOTIFF
                s.SetPrimaryTerrainElevDataSource(source)
                s.SetTerrainElevDataSourceDirectory(source, str(self.terrain))
                s.SetTerrainElevDataSourceSamplingMethod(source, c.SamplingMethod.NEAREST_NEIGHBOR)
                s.SetTerrainElevDataSamplingResolution(self.step_m)
                s.SetResultType(c.ResultType.PATH_LOSS_DB)
                yield s
            finally:
                s.Release()
        finally:
            _slots.release()

    @staticmethod
    def _point(s, tx, rx):
        if _distance(tx, rx) < 250:
            return PathResult(None, -1)
        loss = s.GenerateReceptionPointResult(*rx)
        status = s.GetGenerateStatus()
        return PathResult(loss if not status & 3 and math.isfinite(loss) and loss > 0 else None, status)

    def point(self, tx, rx, ht=12, hr=2, frequency=869.618):
        _coordinate(*rx)
        if _distance(tx, rx) > 200000:
            raise ValueError('Development path work limit')
        with self._simulation(tx, ht, hr, frequency) as s:
            return self._point(s, tx, rx)

    def area(self, tx, bounds, nx, ny, ht=12, hr=2, frequency=869.618):
        south, west, north, east = bounds
        _coordinate(south, west); _coordinate(north, east)
        if not (south < north and west < east and type(nx) is int and type(ny) is int and nx >= 2 and ny >= 2 and nx*ny <= 10000):
            raise ValueError('Invalid or oversized development grid')
        if max(_distance(tx, (lat, lon)) for lat in (south,north) for lon in (west,east)) > 200000:
            raise ValueError('Development path work limit')
        with self._simulation(tx, ht, hr, frequency) as s:
            return self._area_on_simulation(s, tx, bounds, nx, ny)

    def _area_on_simulation(self, s, tx, bounds, nx, ny):
        s.SetReceptionAreaCorners(*bounds)
        s.SetReceptionAreaNumHorizontalPoints(nx)
        s.SetReceptionAreaNumVerticalPoints(ny)
        s.GenerateReceptionAreaResults()
        status = s.GetGenerateStatus()
        rows = []
        for y in range(ny):
            for x in range(nx):
                rx = (s.GetReceptionAreaResultLatitude(x,y), s.GetReceptionAreaResultLongitude(x,y))
                value = s.GetReceptionAreaResultValue(x,y)
                # Aggregate missing flags require per-path checks; never expose invalid loss.
                if _distance(tx, rx) < 250:
                    result = PathResult(None, -1)
                elif status & 3:
                    result = self._point(s, tx, rx)
                    if result.loss_db is not None and (not math.isfinite(value) or abs(value-result.loss_db) > .001):
                        result = PathResult(None, -2)
                else:
                    result = PathResult(value if math.isfinite(value) and value > 0 else None, status)
                rows.append((*rx, result))
        return AreaResult(status, tuple(rows))
