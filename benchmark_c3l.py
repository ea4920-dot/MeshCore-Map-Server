"""C3-L local benchmark wrapper; RF work is implemented in the C3-P2 service."""
import argparse
import json
import os
from pathlib import Path

from stage_c3_assessment_service import assess_fixed_pool


def run(config, db_path, *, pool_size=12, heights=(3, 5, 8, 12, 15),
        max_height_m=15, per_option_work=800000, total_work=8000000,
        total_seconds=300, evaluation_sink=None):
    # CLI compatibility adapter. The service itself never imports Flask.
    import app
    return assess_fixed_pool(
        config, db_path,
        validate_assessment_request=app.validate_coverage_assessment_request,
        open_terrain=app._open_dem, terrain_directory=app.dem_directory,
        assess_coverage=app.run_coverage_assessment,
        pool_size=pool_size, heights=heights, max_height_m=max_height_m,
        per_option_work=per_option_work, total_work=total_work,
        total_seconds=total_seconds, evaluation_sink=evaluation_sink)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input', type=Path, default=Path('synthetic_wardrive/c3i-v2-request.json'))
    p.add_argument('--database', type=Path, default=Path('synthetic_wardrive/c3i-v2/wardriver.sqlite'))
    p.add_argument('--dem-dir', type=Path, default=Path('data/dem'))
    p.add_argument('--output', type=Path, default=Path('c3l-results.json'))
    p.add_argument('--pool-size', type=int, default=12)
    p.add_argument('--heights', nargs='+', type=float, default=[3,5,8,12,15])
    p.add_argument('--max-height', type=float, default=15)
    p.add_argument('--work-per-option', type=int, default=800000)
    p.add_argument('--total-work', type=int, default=8000000)
    p.add_argument('--total-seconds', type=float, default=300)
    a = p.parse_args()
    if not a.input.is_file() or not a.database.is_file() or not a.dem_dir.is_dir():
        p.error('input, synthetic database or DEM directory missing')
    if a.output.exists():
        p.error('output exists; refusing overwrite')
    os.environ['DEM_DATA_DIR'] = str(a.dem_dir.resolve())
    result = run(json.loads(a.input.read_text()),a.database, pool_size=a.pool_size,
                 heights=a.heights,max_height_m=a.max_height,per_option_work=a.work_per_option,
                 total_work=a.total_work,total_seconds=a.total_seconds)
    with a.output.open('x') as f:
        json.dump(result,f,indent=2)
    print(f"Complete site-height options: {result['assessed_complete_options']}; incomplete: {len(result['incomplete'])}; skipped: {len(result['skipped'])}")
    for rank,site in enumerate(result['optimization']['selected'],1):
        print(f"{rank}. {site['site_id']} {site['lat']:.5f},{site['lon']:.5f} at {site['height_m']:g}m; "
              f"distinct={site['marginal_modelled_local_area_m2']/1e6:.2f} km2; "
              f"weighted={site['weighted_marginal_area_m2_equivalent']/1e6:.2f}")
    print('Saved:',a.output)

if __name__ == '__main__':
    main()
