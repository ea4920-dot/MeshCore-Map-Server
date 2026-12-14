"""CRC-Covlib P.1812-7 terrain-only adapter; inland, median conditions."""
import ctypes
import math
from pathlib import Path
from functools import lru_cache

@lru_cache(maxsize=1)
def _engine():
    lib = ctypes.CDLL(str(Path(__file__).resolve().parents[1] / 'vendor/crc1812/libmeshcore_p1812.so'))
    fn = lib.meshcore_p1812
    fn.argtypes = [ctypes.c_double]*7 + [ctypes.c_uint] + [ctypes.POINTER(ctypes.c_double)]*2
    fn.restype = ctypes.c_double
    return fn

def basic_loss(first, second, fractions, elevations, distance_m, ht, hr, frequency_mhz):
    if not (250 <= distance_m <= 3000000 and 30 <= frequency_mhz <= 6000 and 1 <= ht <= 3000 and 1 <= hr <= 3000):
        return None
    n = len(fractions)
    if n < 3 or n > 100000 or n != len(elevations) or fractions[0] != 0 or fractions[-1] != 1:
        return None
    if not all(math.isfinite(x) for x in (*fractions, *elevations)) or any(b <= a for a,b in zip(fractions, fractions[1:])):
        return None
    d = (ctypes.c_double*n)(*(x*distance_m/1000 for x in fractions))
    h = (ctypes.c_double*n)(*elevations)
    loss = _engine()(frequency_mhz/1000, *first, *second, ht, hr, n, d, h)
    return loss if math.isfinite(loss) and loss > 0 else None
