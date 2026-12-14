"""Bounded, request-local GeoTIFF window sampler for RF terrain paths.

The legacy Rasterio ``dataset.sample`` route is retained for unsupported
readers and as an operational fallback (RF_TERRAIN_SAMPLER=legacy).  Pixel
coordinates are calculated by the existing planner; this module never changes
coordinate transformations, terrain resolution or NoData classification.
"""

import os
from collections import OrderedDict

# At most 16 MiB of decoded raster tiles per active RF assessment budget.
# This is *additional* to GDAL's own cache and existing cell-value cache.
WINDOW_CACHE_BYTES = 16 * 1024 * 1024
WINDOW_SIDE = 128


def _window_enabled(dataset):
    if os.environ.get("RF_TERRAIN_SAMPLER", "window").lower() == "legacy":
        return False
    try:
        from rasterio.io import DatasetReaderBase
    except ImportError:
        return False
    return isinstance(dataset, DatasetReaderBase) and dataset.count >= 1


def _cached_cell(dataset, row, col, budget):
    """Return the original stored raster value without interpolation or masking."""
    from rasterio.windows import Window

    tiles = getattr(budget, "terrain_window_cache", None)
    if tiles is None:
        tiles = OrderedDict()
        budget.terrain_window_cache = tiles
        budget.terrain_window_cache_bytes = 0
    tile_row, tile_col = row // WINDOW_SIDE, col // WINDOW_SIDE
    key = (id(dataset), tile_row, tile_col)
    tile = tiles.get(key)
    if tile is not None:
        tiles.move_to_end(key)
    else:
        start_row, start_col = tile_row * WINDOW_SIDE, tile_col * WINDOW_SIDE
        height = min(WINDOW_SIDE, dataset.height - start_row)
        width = min(WINDOW_SIDE, dataset.width - start_col)
        tile = dataset.read(
            1, window=Window(start_col, start_row, width, height), masked=False
        )
        # Refuse to cache any single unexpectedly large allocation.
        size = tile.nbytes
        if size <= WINDOW_CACHE_BYTES:
            while tiles and budget.terrain_window_cache_bytes + size > WINDOW_CACHE_BYTES:
                _, old = tiles.popitem(last=False)
                budget.terrain_window_cache_bytes -= old.nbytes
            tiles[key] = tile
            budget.terrain_window_cache_bytes += size
    return tile[row % WINDOW_SIDE, col % WINDOW_SIDE]


def sample_missed_cells(dataset, misses, budget):
    """Yield samples in original miss order, preserving per-cell fallback.

    ``misses`` is the insertion-ordered mapping from (dataset-id,row,col)
    to (easting,northing,indices).  The caller owns deadline checks and
    the existing first-covering-finite-raster and NoData rules.
    """
    if not _window_enabled(dataset):
        for sample in dataset.sample((x, y) for x, y, _ in misses.values()):
            yield sample[0]
        return

    from rasterio.errors import RasterioError
    for (_, row, col), (x, y, _) in misses.items():
        try:
            yield _cached_cell(dataset, row, col, budget)
        except (RasterioError, OSError, RuntimeError, ValueError, IndexError):
            # Preserve the previous sampling path if window reads fail.
            yield next(dataset.sample([(x, y)]))[0]
