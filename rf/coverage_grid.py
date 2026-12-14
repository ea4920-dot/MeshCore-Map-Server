"""Generate bounded equal-area assessment grids from geographic boundaries.

The grid uses a spherical Lambert azimuthal equal-area projection centered on
the boundary. Geographic edges are densified before projection, then clipped
in projected metres. Antimeridian-crossing and polar/high-latitude regions are
rejected explicitly; see README for the approximation and limits.
"""

import math
from collections.abc import Mapping

AUTHALIC_EARTH_RADIUS_M = 6_371_007.1809
MAX_GRID_CELLS = 100_000
MAX_GRID_CANDIDATE_CELLS = 1_000_000
MAX_TRIANGLE_CLIP_OPERATIONS = 5_000_000
MAX_POLYGON_VERTICES = 128
MAX_PROJECTED_BOUNDARY_VERTICES = 512
MAX_CELL_SIZE_M = 10_000_000
MAX_CELL_ID_INDEX = (1 << 63) - 1
MAX_LATITUDE_DEGREES = 80.0
MAX_PROJECTION_ANGULAR_RADIUS_DEGREES = 80.0
_BOUNDARY_SEGMENT_DEGREES = 0.25
_AREA_RELATIVE_TOLERANCE = 1e-8
_AREA_ABSOLUTE_TOLERANCE_M2 = 1e-6


def _finite_number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except (OverflowError, ValueError):
        raise ValueError(f"{name} must be a finite number") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _coordinate(point, index):
    if not isinstance(point, (list, tuple)) or len(point) != 2:
        raise ValueError(f"polygon point {index} must be a (longitude, latitude) pair")
    lon = _finite_number(point[0], f"polygon point {index} longitude")
    lat = _finite_number(point[1], f"polygon point {index} latitude")
    if not -180 <= lon <= 180:
        raise ValueError(f"polygon point {index} longitude must be in [-180, 180]")
    if not -90 <= lat <= 90:
        raise ValueError(f"polygon point {index} latitude must be in [-90, 90]")
    if abs(lat) > MAX_LATITUDE_DEGREES:
        raise ValueError(
            f"latitudes above {MAX_LATITUDE_DEGREES:g} degrees are unsupported"
        )
    return lon, lat


def _bbox_ring(boundary):
    required = ("west", "south", "east", "north")
    if any(key not in boundary for key in required):
        raise ValueError("bounding area requires west, south, east, and north")
    west, south, east, north = (
        _finite_number(boundary[key], key) for key in required
    )
    if not (-180 <= west <= 180 and -180 <= east <= 180):
        raise ValueError("bounding-area longitudes must be in [-180, 180]")
    if not (-90 <= south <= 90 and -90 <= north <= 90):
        raise ValueError("bounding-area latitudes must be in [-90, 90]")
    if abs(south) > MAX_LATITUDE_DEGREES or abs(north) > MAX_LATITUDE_DEGREES:
        raise ValueError(
            f"latitudes above {MAX_LATITUDE_DEGREES:g} degrees are unsupported"
        )
    if west >= east:
        if west > east:
            raise ValueError("antimeridian-crossing bounding areas are unsupported")
        raise ValueError("bounding area must have positive longitude and latitude spans")
    if east - west >= 180:
        raise ValueError("bounding areas spanning 180 degrees or more are unsupported")
    if south >= north:
        raise ValueError("bounding area must have positive longitude and latitude spans")
    return [
        (west, south),
        (east, south),
        (east, north),
        (west, north),
    ], ((west + east) / 2, (south + north) / 2)


def _parse_boundary(boundary):
    if isinstance(boundary, Mapping):
        if boundary.get("type") == "Polygon":
            coordinates = boundary.get("coordinates")
            if not isinstance(coordinates, (list, tuple)) or len(coordinates) != 1:
                raise ValueError("only a single-ring polygon without holes is supported")
            boundary = coordinates[0]
        elif boundary.get("type") in ("bbox", "BoundingBox") or all(
            key in boundary for key in ("west", "south", "east", "north")
        ):
            ring, center = _bbox_ring(boundary)
            return "bounding_box", ring, center
        else:
            raise ValueError(
                "boundary must be a west/south/east/north mapping or polygon ring"
            )

    if not isinstance(boundary, (list, tuple)) or not boundary:
        raise ValueError("polygon boundary must be a non-empty sequence of points")
    if len(boundary) > MAX_POLYGON_VERTICES + 1:
        raise ValueError(f"polygon exceeds the {MAX_POLYGON_VERTICES}-vertex limit")

    ring = [_coordinate(point, index) for index, point in enumerate(boundary)]
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring.pop()
    if len(ring) < 3:
        raise ValueError("polygon boundary requires at least three distinct points")
    if len(ring) > MAX_POLYGON_VERTICES:
        raise ValueError(f"polygon exceeds the {MAX_POLYGON_VERTICES}-vertex limit")
    if len(set(ring)) != len(ring):
        raise ValueError("polygon boundary contains repeated vertices")
    for index, (lon, _lat) in enumerate(ring):
        next_lon = ring[(index + 1) % len(ring)][0]
        if abs(next_lon - lon) >= 180:
            raise ValueError("antimeridian-crossing polygon boundaries are unsupported")
    _validate_simple_ring(ring)
    if _signed_area(ring) < 0:
        ring.reverse()
    start = min(range(len(ring)), key=lambda index: (ring[index][0], ring[index][1]))
    ring = ring[start:] + ring[:start]
    center = _spherical_vertex_center(ring)
    return "polygon", ring, center


def _orientation(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a, b, point, epsilon):
    return (
        min(a[0], b[0]) - epsilon <= point[0] <= max(a[0], b[0]) + epsilon
        and min(a[1], b[1]) - epsilon <= point[1] <= max(a[1], b[1]) + epsilon
    )


def _segments_intersect(a, b, c, d):
    epsilon = 1e-12
    o1 = _orientation(a, b, c)
    o2 = _orientation(a, b, d)
    o3 = _orientation(c, d, a)
    o4 = _orientation(c, d, b)
    if (
        (o1 > epsilon and o2 < -epsilon or o1 < -epsilon and o2 > epsilon)
        and (o3 > epsilon and o4 < -epsilon or o3 < -epsilon and o4 > epsilon)
    ):
        return True
    return (
        abs(o1) <= epsilon and _on_segment(a, b, c, epsilon)
        or abs(o2) <= epsilon and _on_segment(a, b, d, epsilon)
        or abs(o3) <= epsilon and _on_segment(c, d, a, epsilon)
        or abs(o4) <= epsilon and _on_segment(c, d, b, epsilon)
    )


def _validate_simple_ring(ring):
    count = len(ring)
    for first in range(count):
        a = ring[first]
        b = ring[(first + 1) % count]
        for second in range(first + 1, count):
            if second == first or second == (first + 1) % count:
                continue
            if first == 0 and second == count - 1:
                continue
            c = ring[second]
            d = ring[(second + 1) % count]
            if _segments_intersect(a, b, c, d):
                raise ValueError("polygon boundary must be simple and non-self-intersecting")


def _spherical_vertex_center(ring):
    latitudes = [math.radians(lat) for _lon, lat in ring]
    longitudes = [math.radians(lon) for lon, _lat in ring]
    x = math.fsum(
        sorted(
            math.cos(lat) * math.cos(lon)
            for lat, lon in zip(latitudes, longitudes)
        )
    )
    y = math.fsum(
        sorted(
            math.cos(lat) * math.sin(lon)
            for lat, lon in zip(latitudes, longitudes)
        )
    )
    z = math.fsum(sorted(math.sin(lat) for lat in latitudes))
    if math.sqrt(x * x + y * y + z * z) < 1e-12:
        raise ValueError("polygon has no stable local projection center")
    return math.degrees(math.atan2(y, x)), math.degrees(
        math.atan2(z, math.hypot(x, y))
    )


def _densify_ring(ring):
    dense = []
    for start, end in zip(ring, ring[1:] + ring[:1]):
        steps = max(
            1,
            math.ceil(
                max(abs(end[0] - start[0]), abs(end[1] - start[1]))
                / _BOUNDARY_SEGMENT_DEGREES
            ),
        )
        if len(dense) + steps > MAX_PROJECTED_BOUNDARY_VERTICES:
            raise ValueError(
                f"boundary exceeds the {MAX_PROJECTED_BOUNDARY_VERTICES}-vertex "
                "projection limit after densification"
            )
        for step in range(steps):
            fraction = step / steps
            dense.append(
                (
                    start[0] + (end[0] - start[0]) * fraction,
                    start[1] + (end[1] - start[1]) * fraction,
                )
            )
    return dense


def _project(lon_lat, center_lon_lat):
    lon, lat = map(math.radians, lon_lat)
    lon0, lat0 = map(math.radians, center_lon_lat)
    delta_lon = (lon - lon0 + math.pi) % (2 * math.pi) - math.pi
    sin_lat, cos_lat = math.sin(lat), math.cos(lat)
    sin_lat0, cos_lat0 = math.sin(lat0), math.cos(lat0)
    denominator = (
        1
        + sin_lat0 * sin_lat
        + cos_lat0 * cos_lat * math.cos(delta_lon)
    )
    if denominator <= 0:
        raise ValueError("boundary is outside the supported local projection domain")
    scale = math.sqrt(2 / denominator)
    x = AUTHALIC_EARTH_RADIUS_M * scale * cos_lat * math.sin(delta_lon)
    y = AUTHALIC_EARTH_RADIUS_M * scale * (
        cos_lat0 * sin_lat - sin_lat0 * cos_lat * math.cos(delta_lon)
    )
    return x, y


def _unproject(x_y, center_lon_lat):
    x, y = x_y
    lon0, lat0 = map(math.radians, center_lon_lat)
    rho = math.hypot(x, y)
    if rho == 0:
        return center_lon_lat[0], center_lon_lat[1]
    ratio = rho / (2 * AUTHALIC_EARTH_RADIUS_M)
    if ratio > 1 + 1e-12:
        raise ValueError("representative point is outside the supported projection")
    angular_distance = 2 * math.asin(min(1.0, ratio))
    sin_c, cos_c = math.sin(angular_distance), math.cos(angular_distance)
    latitude = math.asin(
        cos_c * math.sin(lat0) + y * sin_c * math.cos(lat0) / rho
    )
    longitude = lon0 + math.atan2(
        x * sin_c,
        rho * math.cos(lat0) * cos_c - y * math.sin(lat0) * sin_c,
    )
    return math.degrees(longitude), math.degrees(latitude)


def _signed_area(polygon):
    origin_x, origin_y = polygon[0]
    terms = [
        (polygon[index][0] - origin_x)
        * (polygon[(index + 1) % len(polygon)][1] - origin_y)
        - (polygon[(index + 1) % len(polygon)][0] - origin_x)
        * (polygon[index][1] - origin_y)
        for index in range(len(polygon))
    ]
    return math.fsum(sorted(terms)) / 2


def _canonical_ring(ring):
    if _signed_area(ring) < 0:
        ring = list(reversed(ring))
    start = min(range(len(ring)), key=lambda index: (ring[index][0], ring[index][1]))
    return ring[start:] + ring[:start]


def _remove_collinear_vertices(ring):
    result = list(ring)
    changed = True
    while changed and len(result) > 3:
        changed = False
        for index in range(len(result)):
            previous = result[index - 1]
            current = result[index]
            following = result[(index + 1) % len(result)]
            cross = _orientation(previous, current, following)
            scale = max(
                math.hypot(previous[0] - current[0], previous[1] - current[1])
                * math.hypot(following[0] - current[0], following[1] - current[1]),
                1.0,
            )
            if (
                abs(cross) <= scale * 1e-13
                and (previous[0] - current[0]) * (following[0] - current[0])
                + (previous[1] - current[1]) * (following[1] - current[1])
                <= 0
            ):
                del result[index]
                changed = True
                break
    return result


def _point_in_triangle(point, a, b, c):
    values = (
        _orientation(a, b, point),
        _orientation(b, c, point),
        _orientation(c, a, point),
    )
    tolerance = max(
        math.hypot(b[0] - a[0], b[1] - a[1])
        * math.hypot(c[0] - a[0], c[1] - a[1]),
        1.0,
    ) * 1e-12
    return min(values) >= -tolerance


def _triangulate(ring):
    vertices = _remove_collinear_vertices(_canonical_ring(ring))
    if _signed_area(vertices) <= 0:
        raise ValueError("polygon has zero or invalid projected area")
    remaining = list(range(len(vertices)))
    triangles = []
    while len(remaining) > 3:
        ear_found = False
        for position, current_index in enumerate(remaining):
            previous_index = remaining[position - 1]
            next_index = remaining[(position + 1) % len(remaining)]
            a, b, c = (
                vertices[previous_index],
                vertices[current_index],
                vertices[next_index],
            )
            if _orientation(a, b, c) <= 1e-12:
                continue
            if any(
                _point_in_triangle(vertices[other_index], a, b, c)
                for other_index in remaining
                if other_index not in (previous_index, current_index, next_index)
            ):
                continue
            triangles.append((a, b, c))
            del remaining[position]
            ear_found = True
            break
        if not ear_found:
            raise ValueError("polygon could not be triangulated safely")
    final_triangle = tuple(vertices[index] for index in remaining)
    if _orientation(*final_triangle) <= 1e-12:
        raise ValueError("polygon has zero or invalid projected area")
    triangles.append(final_triangle)
    return triangles


def _clip_edge(polygon, axis, bound, keep_greater):
    if not polygon:
        return []
    output = []
    previous = polygon[-1]
    previous_inside = (
        previous[axis] >= bound if keep_greater else previous[axis] <= bound
    )
    for current in polygon:
        current_inside = (
            current[axis] >= bound if keep_greater else current[axis] <= bound
        )
        if current_inside != previous_inside:
            denominator = current[axis] - previous[axis]
            if denominator:
                fraction = (bound - previous[axis]) / denominator
                other_axis = 1 - axis
                intersection = [0.0, 0.0]
                intersection[axis] = bound
                intersection[other_axis] = (
                    previous[other_axis]
                    + fraction * (current[other_axis] - previous[other_axis])
                )
                output.append(tuple(intersection))
        if current_inside:
            output.append(current)
        previous = current
        previous_inside = current_inside
    return output


def _clip_triangle(triangle, xmin, ymin, xmax, ymax):
    polygon = list(triangle)
    polygon = _clip_edge(polygon, 0, xmin, True)
    polygon = _clip_edge(polygon, 0, xmax, False)
    polygon = _clip_edge(polygon, 1, ymin, True)
    polygon = _clip_edge(polygon, 1, ymax, False)
    if len(polygon) < 3:
        return None
    area = abs(_signed_area(polygon))
    if area == 0:
        return None
    return polygon, area


def _polygon_centroid(polygon):
    origin_x, origin_y = polygon[0]
    cross_terms = []
    x_terms = []
    y_terms = []
    for index, point in enumerate(polygon):
        next_point = polygon[(index + 1) % len(polygon)]
        x0, y0 = point[0] - origin_x, point[1] - origin_y
        x1, y1 = next_point[0] - origin_x, next_point[1] - origin_y
        cross = x0 * y1 - x1 * y0
        cross_terms.append(cross)
        x_terms.append((x0 + x1) * cross)
        y_terms.append((y0 + y1) * cross)
    twice_area = math.fsum(cross_terms)
    if twice_area == 0:
        raise ValueError("clipped polygon has zero area")
    return (
        origin_x + math.fsum(x_terms) / (3 * twice_area),
        origin_y + math.fsum(y_terms) / (3 * twice_area),
    )


def _point_in_polygon(point, polygon):
    x, y = point
    inside = False
    for index, (x0, y0) in enumerate(polygon):
        x1, y1 = polygon[(index + 1) % len(polygon)]
        if (
            abs(_orientation((x0, y0), (x1, y1), point)) <= 1e-8
            and _on_segment((x0, y0), (x1, y1), point, 1e-8)
        ):
            return True
        if (y0 > y) != (y1 > y):
            crossing_x = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
            if x < crossing_x:
                inside = not inside
    return inside


def _compensated_add(stats, sum_key, value):
    compensation_key = f"{sum_key}_compensation"
    current = stats[sum_key]
    updated = current + value
    if abs(current) >= abs(value):
        stats[compensation_key] += (current - updated) + value
    else:
        stats[compensation_key] += (value - updated) + current
    stats[sum_key] = updated


def _grid_index(value, cell_size_m):
    ratio = value / cell_size_m
    if not math.isfinite(ratio) or abs(ratio) > MAX_CELL_ID_INDEX - 1:
        raise ValueError("grid coordinates exceed the supported cell-ID range")
    return math.floor(ratio)


def _cell_range(minimum, maximum, cell_size_m):
    first = _grid_index(minimum, cell_size_m)
    ratio = maximum / cell_size_m
    if not math.isfinite(ratio) or abs(ratio) > MAX_CELL_ID_INDEX - 1:
        raise ValueError("grid coordinates exceed the supported cell-ID range")
    last = math.ceil(ratio) - 1
    return first, max(first, last)


def _validate_projection_extent(ring, center):
    lon0, lat0 = map(math.radians, center)
    maximum_distance = 0.0
    for lon, lat in ring:
        phi = math.radians(lat)
        delta_lon = math.radians(lon) - lon0
        cosine = (
            math.sin(lat0) * math.sin(phi)
            + math.cos(lat0) * math.cos(phi) * math.cos(delta_lon)
        )
        maximum_distance = max(maximum_distance, math.degrees(math.acos(max(-1, min(1, cosine)))))
    if maximum_distance > MAX_PROJECTION_ANGULAR_RADIUS_DEGREES:
        raise ValueError(
            "boundary exceeds the supported local projection radius of "
            f"{MAX_PROJECTION_ANGULAR_RADIUS_DEGREES:g} degrees"
        )


def generate_coverage_grid(
    boundary,
    cell_size_m,
    *,
    max_cells=MAX_GRID_CELLS,
    dem_resolution_m=None,
    include_geometry=False,
):
    """Generate clipped equal-area cells for a bbox or one simple polygon ring.

    A bbox is a mapping with ``west``, ``south``, ``east``, and ``north``.
    A polygon is a sequence of ``(longitude, latitude)`` pairs, or a single-ring
    GeoJSON-style ``{"type": "Polygon", "coordinates": [ring]}`` mapping.
    Holes, antimeridian crossing, latitudes beyond 80 degrees, and regions more
    than 80 degrees from their projection center are rejected.

    Returned cell IDs are ``(row, column)`` integers on a grid anchored at the
    projection origin. Each representative sample point has weight equal to
    its clipped cell area; the points are not an unweighted uniform sample.
    Cell size must be at most 10,000,000 m, and ``max_cells`` can lower (but
    not raise) the hard 100,000-cell bound.
    """
    cell_size_m = _finite_number(cell_size_m, "cell_size_m")
    if not 0 < cell_size_m <= MAX_CELL_SIZE_M:
        raise ValueError(f"cell_size_m must be in (0, {MAX_CELL_SIZE_M}]")
    if (
        isinstance(max_cells, bool)
        or not isinstance(max_cells, int)
        or not 1 <= max_cells <= MAX_GRID_CELLS
    ):
        raise ValueError(f"max_cells must be an integer in [1, {MAX_GRID_CELLS}]")
    if dem_resolution_m is not None:
        dem_resolution_m = _finite_number(dem_resolution_m, "dem_resolution_m")
        if dem_resolution_m <= 0:
            raise ValueError("dem_resolution_m must be positive")
        if cell_size_m < dem_resolution_m:
            raise ValueError(
                "cell_size_m must be at least the supplied DEM resolution"
            )

    boundary_type, geographic_ring, center = _parse_boundary(boundary)
    _validate_projection_extent(geographic_ring, center)
    projected_ring = [
        _project(point, center) for point in _densify_ring(geographic_ring)
    ]
    _validate_simple_ring(projected_ring)
    projected_ring = _canonical_ring(projected_ring)
    boundary_area = abs(_signed_area(projected_ring))
    if not math.isfinite(boundary_area) or boundary_area <= 0:
        raise ValueError("boundary must have positive projected area")

    min_x = min(point[0] for point in projected_ring)
    max_x = max(point[0] for point in projected_ring)
    min_y = min(point[1] for point in projected_ring)
    max_y = max(point[1] for point in projected_ring)
    first_col, last_col = _cell_range(min_x, max_x, cell_size_m)
    first_row, last_row = _cell_range(min_y, max_y, cell_size_m)
    candidate_cell_count = (last_col - first_col + 1) * (last_row - first_row + 1)
    if candidate_cell_count > MAX_GRID_CANDIDATE_CELLS:
        raise ValueError(
            "boundary grid extent exceeds the "
            f"{MAX_GRID_CANDIDATE_CELLS}-candidate-cell work limit"
        )

    triangles = _triangulate(projected_ring)
    cells_by_key = {}
    clip_operations = 0
    for triangle in triangles:
        triangle_min_x = min(point[0] for point in triangle)
        triangle_max_x = max(point[0] for point in triangle)
        triangle_min_y = min(point[1] for point in triangle)
        triangle_max_y = max(point[1] for point in triangle)
        col_start, col_end = _cell_range(
            triangle_min_x, triangle_max_x, cell_size_m
        )
        row_start, row_end = _cell_range(
            triangle_min_y, triangle_max_y, cell_size_m
        )
        triangle_cell_count = (col_end - col_start + 1) * (row_end - row_start + 1)
        clip_operations += triangle_cell_count
        if clip_operations > MAX_TRIANGLE_CLIP_OPERATIONS:
            raise ValueError(
                "boundary exceeds the "
                f"{MAX_TRIANGLE_CLIP_OPERATIONS}-operation clipping limit"
            )
        for row in range(row_start, row_end + 1):
            ymin, ymax = row * cell_size_m, (row + 1) * cell_size_m
            for column in range(col_start, col_end + 1):
                xmin, xmax = column * cell_size_m, (column + 1) * cell_size_m
                clipped = _clip_triangle(triangle, xmin, ymin, xmax, ymax)
                if clipped is None:
                    continue
                key = (row, column)
                if key not in cells_by_key:
                    if len(cells_by_key) >= max_cells:
                        raise ValueError(
                            f"generated grid exceeds the {max_cells}-cell limit"
                        )
                    cells_by_key[key] = {
                        "cell_id": key,
                        "grid_row": row,
                        "grid_column": column,
                        "_area": 0.0,
                        "_area_compensation": 0.0,
                        "_moment_x": 0.0,
                        "_moment_x_compensation": 0.0,
                        "_moment_y": 0.0,
                        "_moment_y_compensation": 0.0,
                        "_geometry_fragments": [] if include_geometry else None,
                        "_largest_fragment_area": 0.0,
                        "_largest_fragment_x": 0.0,
                        "_largest_fragment_y": 0.0,
                    }
                polygon, area = clipped
                if include_geometry:
                    cells_by_key[key]["_geometry_fragments"].append(polygon)
                centroid = _polygon_centroid(polygon)
                stats = cells_by_key[key]
                _compensated_add(stats, "_area", area)
                _compensated_add(stats, "_moment_x", area * centroid[0])
                _compensated_add(stats, "_moment_y", area * centroid[1])
                if area > stats["_largest_fragment_area"]:
                    stats["_largest_fragment_area"] = area
                    stats["_largest_fragment_x"] = centroid[0]
                    stats["_largest_fragment_y"] = centroid[1]

    cells = sorted(
        cells_by_key.values(),
        key=lambda cell: (cell["grid_row"], cell["grid_column"]),
    )
    cells_by_key.clear()
    del cells_by_key
    cell_square_area = cell_size_m * cell_size_m
    cell_area_tolerance = max(1e-6, cell_square_area * 1e-10)
    dem_area_m2 = (
        dem_resolution_m * dem_resolution_m
        if dem_resolution_m is not None
        else None
    )
    for cell in cells:
        row, column = cell["grid_row"], cell["grid_column"]
        area = cell["_area"] + cell["_area_compensation"]
        if not math.isfinite(area) or area <= 0:
            raise ValueError("clipped cell has an invalid area")
        if area > cell_square_area + cell_area_tolerance:
            raise ValueError(
                f"clipped cell {row},{column} area {area:.17g} m2 exceeds "
                f"its projected square-cell area {cell_square_area:.17g} m2"
            )
        if area > cell_square_area:
            area = cell_square_area

        x = (cell["_moment_x"] + cell["_moment_x_compensation"]) / area
        y = (cell["_moment_y"] + cell["_moment_y_compensation"]) / area
        if not _point_in_polygon((x, y), projected_ring):
            x = cell["_largest_fragment_x"]
            y = cell["_largest_fragment_y"]
        sample_lon, sample_lat = _unproject((x, y), center)
        clipped = area < cell_square_area - cell_area_tolerance
        cell["area_m2"] = area
        cell["sample_point"] = {"lon": sample_lon, "lat": sample_lat}
        if include_geometry:
            # Each clipped triangle is a non-overlapping part of the true cell.
            # Preserve separate fragments instead of inventing a bounding rectangle.
            cell["geometry"] = {
                "type": "MultiPolygon",
                "coordinates": [
                    [[list(_unproject(point, center)) for point in fragment]
                     + [list(_unproject(fragment[0], center))]]
                    for fragment in cell["_geometry_fragments"]
                ],
            }
        del cell["_geometry_fragments"]
        cell["sample_weight_m2"] = area
        cell["clipped"] = clipped
        cell["below_dem_resolution"] = (
            clipped or area < dem_area_m2 - cell_area_tolerance
            if dem_area_m2 is not None
            else None
        )
        del cell["_area"]
        del cell["_area_compensation"]
        del cell["_moment_x"]
        del cell["_moment_x_compensation"]
        del cell["_moment_y"]
        del cell["_moment_y_compensation"]
        del cell["_largest_fragment_area"]
        del cell["_largest_fragment_x"]
        del cell["_largest_fragment_y"]

    grid_area = math.fsum(sorted(cell["area_m2"] for cell in cells))
    conservation_error = grid_area - boundary_area
    conservation_tolerance = max(
        _AREA_ABSOLUTE_TOLERANCE_M2,
        boundary_area * _AREA_RELATIVE_TOLERANCE,
    )
    if abs(conservation_error) > conservation_tolerance:
        raise RuntimeError(
            "clipped grid failed area conservation: "
            f"{conservation_error:.6g} m2 error exceeds "
            f"{conservation_tolerance:.6g} m2"
        )

    return {
        "boundary_type": boundary_type,
        "projection": "spherical_lambert_azimuthal_equal_area",
        "projection_center": {"lon": center[0], "lat": center[1]},
        "cell_size_m": cell_size_m,
        "dem_resolution_m": dem_resolution_m,
        "dem_resolution_compatible": dem_resolution_m is not None,
        "cell_count": len(cells),
        "boundary_area_m2": boundary_area,
        "grid_area_m2": grid_area,
        "area_conservation_error_m2": conservation_error,
        "area_conservation_tolerance_m2": conservation_tolerance,
        "sample_weighting": (
            "Each representative sample point carries its clipped cell area "
            "as sample_weight_m2."
        ),
        "cells": cells,
    }


def generate_assessment_grid(boundary, cell_size_m, *, max_cells=MAX_GRID_CELLS,
                             dem_resolution_m=None, include_geometry=False):
    """Opt-in rectangular geographic grid; polygons retain clipped LAEA cells.

    Cell centres are regular in degrees, while weights are exact spherical
    rectangle areas. Resolution is nominal at the boundary midpoint.
    """
    import os
    from rf.crc_engine_config import native_grid_enabled
    if not (os.environ.get('RF_CRC_ENGINE') == 'full' and native_grid_enabled()):
        return generate_coverage_grid(boundary, cell_size_m, max_cells=max_cells,
            dem_resolution_m=dem_resolution_m, include_geometry=include_geometry)
    kind, ring, center = _parse_boundary(boundary)
    if kind != 'bounding_box':
        return generate_coverage_grid(boundary, cell_size_m, max_cells=max_cells,
            dem_resolution_m=dem_resolution_m, include_geometry=include_geometry)
    _validate_projection_extent(ring, center)
    size = _finite_number(cell_size_m, 'cell_size_m')
    if not 0 < size <= MAX_CELL_SIZE_M:
        raise ValueError('invalid cell size')
    if type(max_cells) is not int or not 1 <= max_cells <= MAX_GRID_CELLS:
        raise ValueError('invalid max_cells')
    if dem_resolution_m is not None:
        dem_resolution_m = _finite_number(dem_resolution_m, 'dem_resolution_m')
        if not 0 < dem_resolution_m <= size:
            raise ValueError('invalid DEM resolution for cell size')
    west, south = ring[0]
    east, north = ring[2]
    r = AUTHALIC_EARTH_RADIUS_M
    nx = max(1, math.ceil(r * math.radians(east-west) * math.cos(math.radians(center[1])) / size))
    ny = max(1, math.ceil(r * math.radians(north-south) / size))
    if nx * ny > max_cells:
        raise ValueError('boundary exceeds cell limit')
    dx, dy = (east-west)/nx, (north-south)/ny
    def area(a, b):
        return r*r * math.radians(dx) * (math.sin(math.radians(b))-math.sin(math.radians(a)))
    cells = []
    for row in range(ny):
        a, b = south+row*dy, south+(row+1)*dy
        weight = area(a,b)
        for col in range(nx):
            l, h = west+col*dx, west+(col+1)*dx
            cell = dict(cell_id=(row,col), grid_row=row, grid_column=col,
                        area_m2=weight, sample_weight_m2=weight,
                        sample_point=dict(lat=south+(row+.5)*dy, lon=west+(col+.5)*dx),
                        clipped=False, below_dem_resolution=(weight < dem_resolution_m**2 if dem_resolution_m is not None else None))
            if include_geometry:
                cell['geometry'] = {'type':'MultiPolygon','coordinates':[[[[l,a],[h,a],[h,b],[l,b],[l,a]]]]}
            cells.append(cell)
    boundary_area = r*r*math.radians(east-west)*(math.sin(math.radians(north))-math.sin(math.radians(south)))
    total = math.fsum(c['area_m2'] for c in cells)
    tolerance = max(_AREA_ABSOLUTE_TOLERANCE_M2, boundary_area*_AREA_RELATIVE_TOLERANCE)
    if abs(total-boundary_area) > tolerance:
        raise RuntimeError('geographic grid failed area conservation')
    return dict(boundary_type=kind, projection='regular_geographic_spherical',
                projection_center=dict(lon=center[0],lat=center[1]), cell_size_m=size,
                dem_resolution_m=dem_resolution_m, dem_resolution_compatible=dem_resolution_m is not None,
                cell_count=len(cells), boundary_area_m2=boundary_area, grid_area_m2=total,
                area_conservation_error_m2=total-boundary_area, area_conservation_tolerance_m2=tolerance,
                sample_weighting='Spherical rectangle area per geographic cell centre.', cells=cells)
