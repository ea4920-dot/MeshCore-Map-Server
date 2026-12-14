"""Stage 3B: DEM-aligned whole-planner diagnostic benchmark.

Run: python3 -m scripts.benchmark_rust_stage3b_planner --dem-dir ./dem-data --runs 7
This is diagnostic, NOT enforcement of two CPU cores or 1 GiB RAM.
"""
import argparse
import cProfile
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import resource
import statistics
import sys
import time
from unittest.mock import patch


def rss_mib():
    """Current RSS when psutil exists, otherwise platform peak high-water mark."""
    try:
        import psutil
        return psutil.Process().memory_info().rss / (1024 * 1024)
    except ImportError:
        return None


def peak_rss_mib():
    raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return raw / (1024 * 1024) if sys.platform == 'darwin' else raw / 1024


def fixture_module():
    path = Path('tests/planning/test_repeater_planner.py').resolve()
    spec = importlib.util.spec_from_file_location('stage3b_fixture', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def dem_bounds(dem_dir):
    import rasterio
    from rasterio.warp import transform_bounds
    paths = sorted(p for p in Path(dem_dir).rglob('*') if p.suffix.lower() in ('.tif', '.tiff'))
    if not paths:
        raise ValueError(f'No GeoTIFF files under {dem_dir}')
    bounds = []
    for path in paths:
        with rasterio.open(path) as ds:
            if ds.crs is None:
                continue
            b = transform_bounds(ds.crs, 'EPSG:4326', *ds.bounds, densify_pts=21)
            bounds.append((str(path), b))
    if not bounds:
        raise ValueError('No georeferenced GeoTIFF found')
    return bounds


def translate_fixture(rows, repeaters, request, bounds):
    # Preserve the fixture's relative coordinates, moving only its geographic centre.
    # Ensure the entire requested planning rectangle is inside the chosen DEM.
    west, south, east, north = bounds
    area = request['area']
    old_lat = (area['south'] + area['north']) / 2
    old_lon = (area['west'] + area['east']) / 2
    new_lat = (south + north) / 2
    new_lon = (west + east) / 2
    dlat, dlon = new_lat - old_lat, new_lon - old_lon
    moved_area = {k: (v + dlat if k in ('south', 'north') else v + dlon)
                  for k, v in area.items()}
    if not (south < moved_area['south'] < moved_area['north'] < north and
            west < moved_area['west'] < moved_area['east'] < east):
        raise ValueError('DEM is too small for the fixture planning area; use a larger DEM')
    request['area'] = moved_area
    for row in rows:
        if row.get('lat') is not None and row.get('lon') is not None:
            row['lat'] += dlat
            row['lon'] += dlon
    for item in repeaters:
        if item.get('lat') is not None and item.get('lon') is not None:
            item['lat'] += dlat
            item['lon'] += dlon
    return moved_area


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--runs', type=int, default=7)
    parser.add_argument('--dem-dir', type=Path)
    parser.add_argument('--profile', action='store_true')
    parser.add_argument('--output', type=Path, default=Path('stage3b-results.json'))
    args = parser.parse_args()
    if args.runs < 2:
        parser.error('--runs must be >= 2')
    import planning.repeater_planner as planner
    fixture = fixture_module()
    rows = fixture.make_rows()
    repeaters = fixture.directory()
    request = planner.validate_plan_request(fixture.PLAN)
    selected_dem = None
    if args.dem_dir:
        bounds = dem_bounds(args.dem_dir)
        # Prefer the largest tile in degrees (suitable for the current single-DEM fixture).
        selected_dem, selected_bounds = max(bounds, key=lambda x: (x[1][2]-x[1][0])*(x[1][3]-x[1][1]))
        area = translate_fixture(rows, repeaters, request, selected_bounds)
        print(f'DEM selected: {selected_dem}; bounds={selected_bounds}')
        print(f'Fixture moved inside DEM: {area}')
    data = {'runs': args.runs, 'dem_dir': str(args.dem_dir) if args.dem_dir else None,
            'dem_selected': selected_dem, 'cpu_count_visible': os.cpu_count(),
            'cpu_limit_enforced': False, 'memory_limit_enforced': False,
            'rss_start_mib': rss_mib(), 'modes': {}}
    original_assess = planner._assess_terrain
    old_mode = os.environ.get('RF_NUMERIC_ENGINE')
    try:
        reference = None
        for mode in ('python', 'rust'):
            os.environ['RF_NUMERIC_ENGINE'] = mode
            times, terrain_times, hashes = [], [], []
            terrain_counts = None
            for i in range(args.runs + 1):
                timings = []
                def measured_assess(*a, **kw):
                    start = time.perf_counter()
                    try:
                        return original_assess(*a, **kw)
                    finally:
                        timings.append(time.perf_counter() - start)
                profiler = cProfile.Profile() if args.profile and i == 1 else None
                with patch.object(planner, '_assess_terrain', measured_assess):
                    if profiler:
                        profiler.enable()
                    start = time.perf_counter()
                    try:
                        result = planner.plan_repeater_sites(rows, repeaters, request,
                            dem_dir=str(args.dem_dir) if args.dem_dir else None)
                    finally:
                        elapsed = time.perf_counter() - start
                        if profiler:
                            profiler.disable()
                if profiler:
                    path = args.output.with_name(args.output.stem + '-' + mode + '.prof')
                    profiler.dump_stats(str(path))
                    print(f'{mode} cProfile: {path}')
                canonical = json.dumps(result, sort_keys=True, allow_nan=False, separators=(',', ':'))
                if reference is None:
                    reference = canonical
                if canonical != reference:
                    raise AssertionError(f'Planner results differ: {mode}, run={i}')
                if i:
                    times.append(elapsed)
                    terrain_times.append(sum(timings))
                    hashes.append(hashlib.sha256(canonical.encode()).hexdigest())
                    terrain_counts = result.get('terrain_coverage', {})
            data['modes'][mode] = {
                'median_seconds': statistics.median(times), 'times_seconds': times,
                'median_terrain_assessment_seconds': statistics.median(terrain_times),
                'terrain_assessment_called': any(t > 0 for t in terrain_times),
                'terrain_coverage': terrain_counts,
                'result_sha256': hashes[0], 'peak_process_rss_mib': peak_rss_mib(),
                'current_rss_mib': rss_mib(),
            }
            print(f'{mode}: planner={statistics.median(times):.4f}s; '
                  f'terrain={statistics.median(terrain_times):.4f}s; '
                  f'assessed={terrain_counts.get("candidate_sites_assessed", 0) if terrain_counts else 0}; '
                  f'paths={terrain_counts.get("candidate_paths_checked", 0) if terrain_counts else 0}; '
                  f'peak RSS={peak_rss_mib():.1f} MiB')
    finally:
        if old_mode is None:
            os.environ.pop('RF_NUMERIC_ENGINE', None)
        else:
            os.environ['RF_NUMERIC_ENGINE'] = old_mode
    p = data['modes']['python']['median_seconds']
    r = data['modes']['rust']['median_seconds']
    data['rust_vs_python_ratio'] = p/r if r else None
    data['note'] = ('Peak RSS is the process high-water mark, including imports and previous runs; '
                    'CPU and memory limits are NOT enforced. DEM coverage must be checked for '
                    'nonzero assessed sites and paths. This benchmark does not use two workers.')
    args.output.write_text(json.dumps(data, indent=2) + '\n')
    print(f'Rust/Python ratio: {data["rust_vs_python_ratio"]:.2f}x; wrote {args.output}')
    if args.dem_dir and not any(v['terrain_coverage'].get('candidate_sites_assessed', 0)
                                for v in data['modes'].values()):
        raise SystemExit('ERROR: no candidate terrain assessments; benchmark is not representative')


if __name__ == '__main__':
    main()
