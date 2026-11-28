#!/usr/bin/env python3
"""Extract the requested OS Terrain 50 tiles and build a local GeoTIFF mosaic."""

from __future__ import annotations

import argparse
import io
import json
import re
import subprocess
import zipfile
from pathlib import Path

from rasterio.warp import transform_bounds

GRID_LETTERS = "ABCDEFGHJKLMNOPQRSTUVWXYZ"
TILE_PATTERN = re.compile(r"(?P<ref>[a-z]{2}\d{2})_OST50GRID_\d+\.zip$", re.IGNORECASE)


def grid_square_origin(reference: str) -> tuple[int, int]:
    letters = reference[:2].upper()
    first, second = (ord(char) - ord("A") for char in letters)
    if first > 7:
        first -= 1
    if second > 7:
        second -= 1
    easting = ((first - 2) % 5) * 5 + second % 5
    northing = 19 - (first // 5) * 5 - second // 5
    return easting * 100_000, northing * 100_000


def tile_bounds(reference: str) -> tuple[int, int, int, int]:
    base_easting, base_northing = grid_square_origin(reference)
    easting = base_easting + int(reference[2]) * 10_000
    northing = base_northing + int(reference[3]) * 10_000
    return easting, northing, easting + 10_000, northing + 10_000


def parse_tile_header(stream: io.BufferedIOBase) -> dict[str, float]:
    header: dict[str, float] = {}
    required = {"ncols", "nrows", "xllcorner", "yllcorner", "cellsize"}
    while not required.issubset(header):
        line = stream.readline().decode("ascii").split()
        if len(line) != 2:
            raise ValueError("Invalid ASCII Grid header")
        key, value = line
        header[key.lower()] = float(value)
    return header


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("/dem/source/terr50_gagg_gb.zip"))
    parser.add_argument("--output", type=Path, default=Path("/dem/os_terrain50_swindon_oxfordshire.tif"))
    parser.add_argument(
        "--bounds",
        nargs=4,
        type=float,
        metavar=("WEST", "SOUTH", "EAST", "NORTH"),
        default=(-2.0956, 51.4441, -1.1881, 51.8989),
        help="study-area bounds in WGS84 longitude/latitude",
    )
    parser.add_argument("--buffer-km", type=float, default=50.0)
    args = parser.parse_args()

    if args.buffer_km < 0 or args.buffer_km > 150:
        parser.error("--buffer-km must be between 0 and 150")
    west, south, east, north = args.bounds
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        parser.error("--bounds must be an ordered WGS84 bounding box")
    if not args.archive.is_file():
        parser.error(f"OS Terrain 50 archive not found: {args.archive}")

    projected = transform_bounds("EPSG:4326", "EPSG:27700", west, south, east, north, densify_pts=21)
    min_e, min_n, max_e, max_n = projected
    buffer_m = args.buffer_km * 1000
    min_e -= buffer_m
    min_n -= buffer_m
    max_e += buffer_m
    max_n += buffer_m
    if max_e - min_e > 500_000 or max_n - min_n > 500_000:
        parser.error("The buffered study area must be no larger than 500 km per side")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    tile_dir = args.output.parent / "tiles"
    tile_dir.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(args.archive) as source:
        package_by_reference = {}
        for package in source.namelist():
            match = TILE_PATTERN.search(Path(package).name)
            if not match:
                continue
            reference = match.group("ref").upper()
            package_by_reference[reference] = package
        expected_references = []
        easting = int(min_e // 10_000) * 10_000
        while easting < max_e:
            northing = int(min_n // 10_000) * 10_000
            while northing < max_n:
                for first in GRID_LETTERS:
                    for second in GRID_LETTERS:
                        base_easting, base_northing = grid_square_origin(first + second)
                        if (
                            base_easting <= easting < base_easting + 100_000
                            and base_northing <= northing < base_northing + 100_000
                        ):
                            reference = (
                                f"{first}{second}"
                                f"{(easting - base_easting) // 10_000}"
                                f"{(northing - base_northing) // 10_000}"
                            )
                            expected_references.append(reference)
                            break
                    else:
                        continue
                    break
                northing += 10_000
            easting += 10_000

        packages = []
        missing_tiles = []
        for reference in expected_references:
            package = package_by_reference.get(reference)
            if package is None:
                missing_tiles.append(reference)
                continue
            tile_min_e, tile_min_n, tile_max_e, tile_max_n = tile_bounds(reference)
            if tile_min_e < max_e and tile_max_e > min_e and tile_min_n < max_n and tile_max_n > min_n:
                packages.append((reference, package))

        extracted_tiles: list[Path] = []
        for reference, package in sorted(packages):
            with zipfile.ZipFile(io.BytesIO(source.read(package))) as tile_archive:
                asc_member = next(
                    (name for name in tile_archive.namelist() if Path(name).suffix.lower() == ".asc"),
                    None,
                )
                if asc_member is None:
                    missing_tiles.append(reference)
                    continue
                with tile_archive.open(asc_member) as asc_stream:
                    header = parse_tile_header(asc_stream)
                expected = tile_bounds(reference)
                actual = (
                    int(header["xllcorner"]),
                    int(header["yllcorner"]),
                    int(header["xllcorner"] + header["ncols"] * header["cellsize"]),
                    int(header["yllcorner"] + header["nrows"] * header["cellsize"]),
                )
                if actual != expected or header["cellsize"] != 50:
                    raise ValueError(f"{reference}: unexpected OS Terrain 50 tile bounds or resolution")

                tile_path = tile_dir / f"{reference}.asc"
                tile_path.write_bytes(tile_archive.read(asc_member))
                extracted_tiles.append(tile_path)

        if not extracted_tiles:
            raise RuntimeError("No matching OS Terrain 50 tiles were found in the archive")

    vrt_path = tile_dir / "regional-mosaic.vrt"
    build = [
        "gdalbuildvrt",
        "-q",
        "-a_srs",
        "EPSG:27700",
        "-srcnodata",
        "-9999",
        "-vrtnodata",
        "-9999",
        str(vrt_path),
        *(str(path) for path in extracted_tiles),
    ]
    subprocess.run(build, check=True)
    subprocess.run(
        [
            "gdal_translate",
            "-q",
            "-a_nodata",
            "-9999",
            "-co",
            "COMPRESS=DEFLATE",
            "-co",
            "PREDICTOR=3",
            "-co",
            "TILED=YES",
            "-co",
            "BIGTIFF=IF_SAFER",
            str(vrt_path),
            str(args.output),
        ],
        check=True,
    )
    vrt_path.unlink(missing_ok=True)

    print(
        json.dumps(
            {
                "source": str(args.archive),
                "output": str(args.output),
                "crs": "EPSG:27700",
                "resolution_m": 50,
                "bounds_epsg27700": [min_e, min_n, max_e, max_n],
                "selected_tiles": [path.stem for path in extracted_tiles],
                "missing_tiles": missing_tiles,
                "tile_count": len(extracted_tiles),
                "output_bytes": args.output.stat().st_size,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
