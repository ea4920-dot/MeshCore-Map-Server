"""Experimental numerical-only benchmark, NOT end-to-end planner speedup."""
import statistics
import time
import _meshcore_rf_native as native

if not hasattr(native, 'evaluate_profiles_batch'):
    raise SystemExit('Rebuild native module using maturin develop --release')
profiles = []
for i in range(512):
    fractions = [j / 1000 for j in range(1001)]
    elevations = [float(i % 7)] * 1001
    profiles.append((fractions, elevations, 1500., 10., 10., 869.618, True, 6371008.8))

def measure(fn):
    samples = []
    for _ in range(4):
        start = time.perf_counter()
        result = fn()
        samples.append(time.perf_counter() - start)
        assert len(result) == len(profiles)
    return statistics.median(samples)

scalar = measure(lambda: [native.evaluate_profile(*p, None) for p in profiles])
batch = measure(lambda: native.evaluate_profiles_batch(profiles))
print(f'scalar median: {scalar:.4f}s; two-worker batch median: {batch:.4f}s; ratio: {scalar/batch:.2f}x')
print('Numerical-only benchmark. Planner/DEM speed and 1GB memory compliance NOT established.')
