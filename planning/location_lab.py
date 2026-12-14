"""Experimental, passive repeater-location estimation from attributed receptions."""

import math
import os
import time
from pathlib import Path

from wardriving.protocol import build_index, classify

MAX_OBSERVATION_SCAN = 10000
MAX_ESTIMATE_OBSERVATIONS = 300
MAX_GRID_SIZE = 41
MIN_GRID_SIZE = 11
CALCULATION_TIME_LIMIT_SECONDS = 10.0
MIN_OBSERVATIONS = 8
MIN_LOCATIONS = 6
MIN_SESSIONS = 2
MIN_GEOMETRY_MAJOR_STD_M = 1500.0
MIN_GEOMETRY_MINOR_STD_M = 500.0
MIN_GEOMETRY_EIGENVALUE_RATIO = 0.05
RSSI_MIN = -200.0
RSSI_MAX = 20.0
EARTH_RADIUS_M = 6_371_008.8


class InsufficientEvidence(ValueError):
    """Raised when receptions cannot support a useful geographic estimate."""

    def __init__(self, message, diagnostics=None):
        super().__init__(message)
        self.diagnostics = diagnostics


class EstimationTimeout(TimeoutError):
    """Raised when the bounded candidate calculation exceeds its time budget."""


def _finite_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _valid_position(lat, lon):
    return (
        lat is not None
        and lon is not None
        and -90 <= lat <= 90
        and -180 <= lon <= 180
    )


def _reception_signature(row):
    return (
        row.get("session_id"),
        row.get("ts"),
        round(row["lat"], 6),
        round(row["lon"], 6),
        round(row["rssi"], 2),
        (row.get("payload_hex") or "").lower(),
        row.get("node_id"),
    )


def attribute_receptions(rows, directory):
    """Count eligible unique-last-hop receptions without treating them as identity."""
    index = build_index(directory)
    stats = {
        repeater["public_key"]: {
            "observation_count": 0,
            "locations": set(),
            "sessions": set(),
        }
        for repeater in directory
    }
    valid_by_key = {key: [] for key in stats}
    seen = set()
    diagnostics = {
        "invalid_gps": 0,
        "invalid_rssi": 0,
        "ambiguous_route_hash": 0,
        "unmatched_route": 0,
        "duplicates": 0,
    }

    for row in rows:
        if row["kind"] != "packet":
            continue
        lat = _finite_number(row["lat"])
        lon = _finite_number(row["lon"])
        rssi = _finite_number(row["rssi"])
        if not _valid_position(lat, lon):
            diagnostics["invalid_gps"] += 1
            continue
        if rssi is None or not RSSI_MIN <= rssi <= RSSI_MAX:
            diagnostics["invalid_rssi"] += 1
            continue

        payload = row["payload_hex"]
        evidence = classify(payload, index)
        if evidence["evidence"] == "ambiguous":
            diagnostics["ambiguous_route_hash"] += 1
            continue
        key = evidence["repeater_key"]
        if key is None:
            diagnostics["unmatched_route"] += 1
            continue

        item = {
            "lat": lat,
            "lon": lon,
            "rssi": rssi,
            "session_id": row["session_id"],
            "ts": row["ts"],
            "payload_hex": payload,
            "node_id": row["node_id"],
        }
        signature = _reception_signature(item)
        if signature in seen:
            diagnostics["duplicates"] += 1
            continue
        seen.add(signature)
        valid_by_key[key].append(item)
        stats[key]["observation_count"] += 1
        stats[key]["locations"].add((round(lat, 4), round(lon, 4)))
        stats[key]["sessions"].add(row["session_id"])

    for key, value in stats.items():
        value["distinct_location_count"] = len(value.pop("locations"))
        value["session_count"] = len(value.pop("sessions"))
    return valid_by_key, stats, diagnostics


def _local_xy(lat, lon, origin_lat, origin_lon):
    scale = math.cos(math.radians(origin_lat))
    x = math.radians(lon - origin_lon) * EARTH_RADIUS_M * max(abs(scale), 1e-6)
    y = math.radians(lat - origin_lat) * EARTH_RADIUS_M
    return x, y


def _lat_lon(x, y, origin_lat, origin_lon):
    scale = math.cos(math.radians(origin_lat))
    lat = origin_lat + math.degrees(y / EARTH_RADIUS_M)
    lon = origin_lon + math.degrees(x / (EARTH_RADIUS_M * max(abs(scale), 1e-6)))
    return lat, lon


def distance_km(lat1, lon1, lat2, lon2):
    """Great-circle distance used for validation and uncertainty calculations."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a))) / 1000


def _prepare_observations(observations):
    seen = set()
    prepared = []
    for raw in observations:
        lat = _finite_number(raw.get("lat"))
        lon = _finite_number(raw.get("lon"))
        rssi = _finite_number(raw.get("rssi"))
        session = raw.get("session_id")
        if not _valid_position(lat, lon) or rssi is None or not RSSI_MIN <= rssi <= RSSI_MAX:
            continue
        if not isinstance(session, str) or not session:
            continue
        item = {**raw, "lat": lat, "lon": lon, "rssi": rssi}
        signature = _reception_signature(item)
        if signature in seen:
            continue
        seen.add(signature)
        prepared.append(item)
    return prepared


def _geometry(observations, origin_lat, origin_lon):
    positions = [_local_xy(row["lat"], row["lon"], origin_lat, origin_lon) for row in observations]
    xs = [point[0] for point in positions]
    ys = [point[1] for point in positions]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    xx = sum((x - mean_x) ** 2 for x in xs) / len(xs)
    yy = sum((y - mean_y) ** 2 for y in ys) / len(ys)
    xy = sum((x - mean_x) * (y - mean_y) for x, y in positions) / len(xs)
    root = math.sqrt(max(0.0, (xx - yy) ** 2 + 4 * xy * xy))
    major = max(0.0, (xx + yy + root) / 2)
    minor = max(0.0, (xx + yy - root) / 2)
    return positions, xs, ys, major, minor


def _convex_hull(points):
    ordered = sorted(set(points))
    if len(ordered) <= 1:
        return ordered

    def cross(origin, first, second):
        return ((first[0] - origin[0]) * (second[1] - origin[1])
                - (first[1] - origin[1]) * (second[0] - origin[0]))

    lower = []
    for point in ordered:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)
    upper = []
    for point in reversed(ordered):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)
    return lower[:-1] + upper[:-1]


def _maximum_pair_distance_km(locations, origin_lat, origin_lon):
    if len(locations) < 2:
        return 0.0
    projected = {
        _local_xy(lat, lon, origin_lat, origin_lon): (lat, lon)
        for lat, lon in locations
    }
    hull = _convex_hull(projected)
    if len(hull) == 1:
        return 0.0
    if len(hull) == 2:
        candidates = [(hull[0], hull[1])]
    else:
        candidates = []
        opposite = 1
        count = len(hull)
        for index in range(count):
            next_index = (index + 1) % count
            edge_x = hull[next_index][0] - hull[index][0]
            edge_y = hull[next_index][1] - hull[index][1]

            def area(point):
                return abs(edge_x * (point[1] - hull[index][1])
                           - edge_y * (point[0] - hull[index][0]))

            while area(hull[(opposite + 1) % count]) > area(hull[opposite]):
                opposite = (opposite + 1) % count
            candidates.append((hull[index], hull[opposite]))
            candidates.append((hull[next_index], hull[opposite]))
    return max(
        distance_km(*projected[first], *projected[second])
        for first, second in candidates
    )


def diagnose_observations(observations):
    """Return evidence counts, geographic diagnostics, and specific thresholds."""
    prepared = _prepare_observations(observations)
    locations = sorted({
        (round(row["lat"], 4), round(row["lon"], 4))
        for row in prepared
    })
    session_counts = {}
    for row in prepared:
        session_counts[row["session_id"]] = session_counts.get(row["session_id"], 0) + 1
    qualifying_sessions = {
        session for session, count in session_counts.items() if count >= 3
    }
    estimation_observations = [
        row for row in prepared if row["session_id"] in qualifying_sessions
    ]
    estimation_locations = sorted({
        (round(row["lat"], 4), round(row["lon"], 4))
        for row in estimation_observations
    })

    if locations:
        origin_lat = sum(lat for lat, _ in locations) / len(locations)
        origin_lon = sum(lon for _, lon in locations) / len(locations)
        _, xs, ys, major, minor = _geometry(
            [{"lat": lat, "lon": lon} for lat, lon in locations],
            origin_lat,
            origin_lon,
        )
        east_west_km = (max(xs) - min(xs)) / 1000
        north_south_km = (max(ys) - min(ys)) / 1000
        maximum_distance_km = _maximum_pair_distance_km(
            locations, origin_lat, origin_lon
        )
        extent = {
            "south": min(lat for lat, _ in locations),
            "west": min(lon for _, lon in locations),
            "north": max(lat for lat, _ in locations),
            "east": max(lon for _, lon in locations),
        }
    else:
        origin_lat = origin_lon = 0.0
        east_west_km = north_south_km = 0.0
        maximum_distance_km = 0.0
        extent = None

    geometry_locations = estimation_locations or locations
    if geometry_locations:
        geometry_origin_lat = sum(lat for lat, _ in geometry_locations) / len(geometry_locations)
        geometry_origin_lon = sum(lon for _, lon in geometry_locations) / len(geometry_locations)
        _, _, _, major_eigenvalue, minor_eigenvalue = _geometry(
            [{"lat": lat, "lon": lon} for lat, lon in geometry_locations],
            geometry_origin_lat,
            geometry_origin_lon,
        )
        major_std_km = math.sqrt(major_eigenvalue) / 1000
        minor_std_km = math.sqrt(minor_eigenvalue) / 1000
        geometry_score = minor_eigenvalue / major_eigenvalue if major_eigenvalue > 0 else 0.0
    else:
        major_std_km = minor_std_km = geometry_score = 0.0

    thresholds = [
        {
            "name": "minimum_observations",
            "actual": len(estimation_observations),
            "minimum": MIN_OBSERVATIONS,
            "passed": len(prepared) >= MIN_OBSERVATIONS,
            "unit": "eligible receptions",
            "category": "insufficient_observation_count",
        },
        {
            "name": "minimum_independent_locations",
            "actual": len(estimation_locations),
            "minimum": MIN_LOCATIONS,
            "passed": len(locations) >= MIN_LOCATIONS,
            "unit": "distinct GPS locations",
            "category": "insufficient_independent_locations",
        },
        {
            "name": "minimum_contributing_sessions",
            "actual": len(qualifying_sessions),
            "minimum": MIN_SESSIONS,
            "passed": len(qualifying_sessions) >= MIN_SESSIONS,
            "unit": "sessions with at least 3 receptions",
            "category": "insufficient_sessions",
        },
        {
            "name": "major_axis_spread",
            "actual": major_std_km,
            "minimum": MIN_GEOMETRY_MAJOR_STD_M / 1000,
            "passed": major_std_km >= MIN_GEOMETRY_MAJOR_STD_M / 1000,
            "unit": "km standard deviation",
            "category": "insufficient_geographic_spread",
        },
        {
            "name": "minor_axis_spread",
            "actual": minor_std_km,
            "minimum": MIN_GEOMETRY_MINOR_STD_M / 1000,
            "passed": minor_std_km >= MIN_GEOMETRY_MINOR_STD_M / 1000,
            "unit": "km standard deviation",
            "category": "insufficient_geographic_spread",
        },
        {
            "name": "two_dimensional_geometry",
            "actual": geometry_score,
            "minimum": MIN_GEOMETRY_EIGENVALUE_RATIO,
            "passed": geometry_score >= MIN_GEOMETRY_EIGENVALUE_RATIO,
            "unit": "minor/major covariance eigenvalue ratio",
            "category": "insufficient_geographic_spread",
        },
    ]
    failed = [threshold for threshold in thresholds if not threshold["passed"]]
    return {
        "observation_count": len(prepared),
        "distinct_location_count": len(locations),
        "session_count": len(session_counts),
        "estimation_session_count": len(qualifying_sessions),
        "estimation_observation_count": len(estimation_observations),
        "estimation_distinct_location_count": len(estimation_locations),
        "geographic_extent": extent,
        "maximum_pair_distance_km": maximum_distance_km,
        "east_west_spread_km": east_west_km,
        "north_south_spread_km": north_south_km,
        "major_axis_std_km": major_std_km,
        "minor_axis_std_km": minor_std_km,
        "geometry_score": geometry_score,
        "geometry_score_definition": "minor covariance eigenvalue / major covariance eigenvalue (0-1)",
        "thresholds": thresholds,
        "failed_thresholds": [threshold["name"] for threshold in failed],
        "failure_categories": sorted({threshold["category"] for threshold in failed}),
        "failure_reasons": [
            f"{threshold['name']}: {threshold['actual']:.3f} {threshold['unit']}; "
            f"minimum is {threshold['minimum']:.3f}"
            for threshold in failed
        ],
        "receptions": [
            {
                "lat": row["lat"],
                "lon": row["lon"],
                "rssi": row["rssi"],
                "session": row["session_id"],
                "ts": row.get("ts"),
            }
            for row in prepared
        ],
        "_prepared_observations": prepared,
    }


def _score_candidate(position, grouped, exponent):
    session_errors = []
    for observations in grouped.values():
        transformed = []
        for row in observations:
            x, y = position
            ox, oy = row["_xy"]
            distance = max(100.0, math.hypot(x - ox, y - oy))
            transformed.append(row["rssi"] + 10 * exponent * math.log10(distance))
        mean = sum(transformed) / len(transformed)
        session_errors.append(sum((value - mean) ** 2 for value in transformed) / len(transformed))
    return sum(session_errors) / len(session_errors)


def _open_dem(dem_dir):
    if not dem_dir:
        return [], "Terrain unavailable", "No DEM_DATA_DIR is configured"
    path = Path(dem_dir)
    if not path.is_dir():
        return [], "Terrain unavailable", "Configured DEM directory is unavailable"
    try:
        files = sorted(
            file for file in path.iterdir()
            if file.is_file() and file.suffix.lower() in (".tif", ".tiff")
        )
    except OSError as error:
        return [], "Terrain unavailable", f"DEM directory could not be read ({type(error).__name__})"
    if not files:
        return [], "Terrain unavailable", "No GeoTIFF DEM files found in the configured directory"
    if len(files) > 16:
        return [], "Terrain unavailable", "DEM directory exceeds the 16-file processing limit"
    datasets = []
    try:
        import rasterio
        for file in files:
            datasets.append(rasterio.open(file))
    except (ImportError, OSError, ValueError) as error:
        for dataset in datasets:
            dataset.close()
        return [], "Terrain unavailable", f"DEM could not be opened ({type(error).__name__})"
    return datasets, "Terrain analysis performed", None


def _sample_elevation(datasets, lat, lon):
    from rasterio.warp import transform

    for dataset in datasets:
        if dataset.crs is None:
            continue
        try:
            x, y = transform("EPSG:4326", dataset.crs, [lon], [lat])
            col, row = dataset.index(x[0], y[0])
            if not (0 <= row < dataset.height and 0 <= col < dataset.width):
                continue
            value = next(dataset.sample([(x[0], y[0])]))[0]
            if dataset.nodata is not None and value == dataset.nodata:
                continue
            elevation = _finite_number(value)
            if elevation is not None:
                return elevation
        except (IndexError, ValueError, TypeError):
            continue
    return None


def _obstruction_fraction(datasets, candidate, observations, tx_height, rx_height):
    candidate_lat, candidate_lon = candidate
    candidate_elevation = _sample_elevation(datasets, candidate_lat, candidate_lon)
    if candidate_elevation is None:
        return None
    tested = 0
    obstructed = 0
    for row in observations:
        receiver_elevation = _sample_elevation(datasets, row["lat"], row["lon"])
        if receiver_elevation is None:
            continue
        tested += 1
        blocked = False
        for step in range(1, 8):
            fraction = step / 8
            lat = candidate_lat + (row["lat"] - candidate_lat) * fraction
            lon = candidate_lon + (row["lon"] - candidate_lon) * fraction
            terrain = _sample_elevation(datasets, lat, lon)
            if terrain is None:
                continue
            line_height = (
                candidate_elevation + tx_height
                + (receiver_elevation + rx_height - candidate_elevation - tx_height) * fraction
            )
            if terrain > line_height:
                blocked = True
                break
        if blocked:
            obstructed += 1
    return obstructed / tested if tested else None


def estimate_location(observations, grid_size=31, dem_dir=None):
    """Estimate a position using only receptions; no directory coordinates are accepted."""
    if isinstance(grid_size, bool) or not isinstance(grid_size, int) or not MIN_GRID_SIZE <= grid_size <= MAX_GRID_SIZE or grid_size % 2 == 0:
        raise ValueError(f"grid_size must be an odd integer between {MIN_GRID_SIZE} and {MAX_GRID_SIZE}")
    analysis = diagnose_observations(observations)
    prepared = analysis["_prepared_observations"]
    if len(prepared) > MAX_ESTIMATE_OBSERVATIONS:
        raise ValueError(f"At most {MAX_ESTIMATE_OBSERVATIONS} eligible observations may be estimated")

    if analysis["failed_thresholds"]:
        reasons = "; ".join(analysis["failure_reasons"])
        raise InsufficientEvidence(f"Insufficient evidence: {reasons}", diagnostics=analysis)

    session_counts = {}
    for row in prepared:
        session_counts[row["session_id"]] = session_counts.get(row["session_id"], 0) + 1
    sessions = {
        session for session, count in session_counts.items() if count >= 3
    }
    prepared = [row for row in prepared if row["session_id"] in sessions]
    if len(prepared) < MIN_OBSERVATIONS:
        raise InsufficientEvidence(
            "Insufficient evidence: too few receptions remain after session consistency checks",
            diagnostics=analysis,
        )

    estimate_locations = sorted({
        (round(row["lat"], 4), round(row["lon"], 4))
        for row in prepared
    })
    origin_lat = sum(lat for lat, _ in estimate_locations) / len(estimate_locations)
    origin_lon = sum(lon for _, lon in estimate_locations) / len(estimate_locations)
    _, xs, ys, major, minor = _geometry(
        [{"lat": lat, "lon": lon} for lat, lon in estimate_locations],
        origin_lat,
        origin_lon,
    )
    positions = [
        _local_xy(row["lat"], row["lon"], origin_lat, origin_lon)
        for row in prepared
    ]

    grouped = {}
    for row, position in zip(prepared, positions):
        row["_xy"] = position
        grouped.setdefault(row["session_id"], []).append(row)

    x_span, y_span = max(xs) - min(xs), max(ys) - min(ys)
    margin_x = max(3000.0, x_span * 0.75)
    margin_y = max(3000.0, y_span * 0.75)
    left = max(-200_000.0, min(xs) - margin_x)
    right = min(200_000.0, max(xs) + margin_x)
    bottom = max(-200_000.0, min(ys) - margin_y)
    top = min(200_000.0, max(ys) + margin_y)
    grid_x = [left + (right - left) * index / (grid_size - 1) for index in range(grid_size)]
    grid_y = [bottom + (top - bottom) * index / (grid_size - 1) for index in range(grid_size)]
    candidates = [(x, y) for y in grid_y for x in grid_x]
    exponents = (1.8, 2.1, 2.4, 2.7, 3.0, 3.3, 3.6)
    scored = []
    deadline = time.monotonic() + CALCULATION_TIME_LIMIT_SECONDS
    for position in candidates:
        if time.monotonic() > deadline:
            raise EstimationTimeout("Location estimate exceeded its 10-second calculation limit")
        values = [(_score_candidate(position, grouped, exponent), exponent) for exponent in exponents]
        score, exponent = min(values)
        scored.append((score, exponent, position))
    scored.sort(key=lambda result: (result[0], result[2][1], result[2][0]))

    terrain_status = "Terrain unavailable"
    terrain_warning = None
    terrain_obstruction = None
    quality_score = scored[0][0]
    datasets, terrain_status, terrain_warning = _open_dem(dem_dir)
    if datasets:
        try:
            from rasterio.errors import RasterioError

            try:
                tx_height = float(os.getenv("LAB_TX_ANTENNA_HEIGHT_M", "10"))
                rx_height = float(os.getenv("LAB_RX_ANTENNA_HEIGHT_M", "2"))
            except ValueError as error:
                raise ValueError("LAB_TX_ANTENNA_HEIGHT_M and LAB_RX_ANTENNA_HEIGHT_M must be numeric") from error
            if not (math.isfinite(tx_height) and math.isfinite(rx_height) and 0 <= tx_height <= 1000 and 0 <= rx_height <= 1000):
                raise ValueError("Configured antenna heights must be between 0 and 1000 metres")
            terrain_observations = prepared[::max(1, math.ceil(len(prepared) / 48))]
            evaluated = []
            for baseline_score, exponent, position in scored[:50]:
                if time.monotonic() > deadline:
                    raise EstimationTimeout("Terrain analysis exceeded the 10-second calculation limit")
                lat, lon = _lat_lon(position[0], position[1], origin_lat, origin_lon)
                obstruction = _obstruction_fraction(
                    datasets, (lat, lon), terrain_observations, tx_height, rx_height
                )
                if obstruction is not None:
                    evaluated.append((baseline_score + 16 * obstruction, baseline_score, exponent, position, obstruction))
            if evaluated:
                evaluated.sort(key=lambda result: (result[0], result[3][1], result[3][0]))
                terrain_obstruction = evaluated[0][4]
                winner = (evaluated[0][1], evaluated[0][2], evaluated[0][3])
                quality_score = evaluated[0][0]
                uncertainty_candidates = [
                    (result[0], result[3]) for result in evaluated
                ]
                terrain_status = "Terrain analysis performed"
            else:
                terrain_status = "Terrain unavailable"
                terrain_warning = "The DEM did not cover enough candidate and observation locations"
                winner = scored[0]
                quality_score = winner[0]
                uncertainty_candidates = [(score, position) for score, _, position in scored]
        except (OSError, RasterioError) as error:
            terrain_status = "Terrain unavailable"
            terrain_warning = f"DEM could not be sampled ({type(error).__name__})"
            winner = scored[0]
            quality_score = winner[0]
            uncertainty_candidates = [(score, position) for score, _, position in scored]
        finally:
            for dataset in datasets:
                dataset.close()
    else:
        winner = scored[0]
        uncertainty_candidates = [(score, position) for score, _, position in scored]

    best_score, best_exponent, best_position = winner
    best_lat, best_lon = _lat_lon(best_position[0], best_position[1], origin_lat, origin_lon)
    dx = (right - left) / (grid_size - 1)
    dy = (top - bottom) / (grid_size - 1)
    if (
        best_position[0] <= left + dx / 2
        or best_position[0] >= right - dx / 2
        or best_position[1] <= bottom + dy / 2
        or best_position[1] >= top - dy / 2
    ):
        raise InsufficientEvidence(
            "Best candidate lies on the search boundary; observations do not constrain the location",
            diagnostics=analysis,
        )
    score_limit = quality_score + max(4.0, quality_score * 0.25)
    plausible = [position for score, position in uncertainty_candidates if score <= score_limit]
    uncertainty_m = max(
        math.hypot(dx, dy),
        max((math.hypot(position[0] - best_position[0], position[1] - best_position[1]) for position in plausible), default=0.0),
    )
    search_radius_m = max(
        math.hypot(x - best_position[0], y - best_position[1])
        for x in (left, right)
        for y in (bottom, top)
    )
    if uncertainty_m >= search_radius_m * 0.75:
        raise InsufficientEvidence(
            "RSSI scores do not sufficiently constrain a location within the candidate region",
            diagnostics=analysis,
        )
    session_rmse = {}
    for session, group in grouped.items():
        transformed = []
        for row in group:
            ox, oy = row["_xy"]
            d = max(100.0, math.hypot(best_position[0] - ox, best_position[1] - oy))
            transformed.append(row["rssi"] + 10 * best_exponent * math.log10(d))
        mean = sum(transformed) / len(transformed)
        session_rmse[session] = math.sqrt(sum((value - mean) ** 2 for value in transformed) / len(transformed))
    warnings = [
        "A unique last-hop hash is probabilistic route evidence, not authenticated transmitter identity.",
        "Transmit power is unknown; per-session signal offsets are fitted and the path-loss exponent is approximate.",
        "Terrain line of sight is approximate and does not prove radio connectivity."
    ]
    if max(session_rmse.values(), default=0) > 12:
        warnings.append("RSSI patterns are inconsistent within at least one recording session.")
    if terrain_warning:
        warnings.append(terrain_warning)
    return {
        "estimated_location": {"lat": best_lat, "lon": best_lon},
        "uncertainty_radius_km": uncertainty_m / 1000,
        "uncertainty_region": {"type": "circle", "radius_km": uncertainty_m / 1000},
        "observation_count": analysis["observation_count"],
        "distinct_location_count": analysis["distinct_location_count"],
        "session_count": analysis["session_count"],
        "estimation_observation_count": len(prepared),
        "estimation_session_count": len(grouped),
        "diagnostics": {
            key: value for key, value in analysis.items()
            if not key.startswith("_") and key != "receptions"
        },
        "geographic_distribution": {
            "north_south_km": y_span / 1000,
            "east_west_km": x_span / 1000,
            "major_axis_km": math.sqrt(major) * 2 / 1000,
            "minor_axis_km": math.sqrt(minor) * 2 / 1000,
        },
        "session_rmse_db": session_rmse,
        "path_loss_exponent": best_exponent,
        "model_residual_db2": best_score,
        "candidate_count": len(candidates),
        "terrain_status": terrain_status,
        "terrain_obstruction_fraction": terrain_obstruction,
        "warnings": warnings,
    }
