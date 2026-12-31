"""Explainable, passive candidate-site planning from reception and survey data."""

import math
import time
from collections import Counter
from collections.abc import Mapping
from datetime import datetime
from itertools import islice

from terrain_window_sampler import sample_missed_cells

from location_lab import (
    EARTH_RADIUS_M,
    _finite_number,
    _local_xy,
    _open_dem,
    _sample_elevation,
    distance_km,
)
from coverage import build_index, classify
from rf_link_budget import (
    RadioPathParameters,
    calculate_bidirectional_link_budget,
)
from connectivity_evidence import extract_connectivity_evidence
from connectivity_graph import (
    MAX_GRAPH_DIAGNOSTIC_REPEATER_KEYS,
    build_connectivity_graph,
    evidence_counts_by_session,
    nodes_with_inferred_connections,
    summarize_repeater_connectivity,
    weakly_connected_components,
)

MAX_PLANNING_ROWS = 10_000
MAX_CONNECTIVITY_DIAGNOSTIC_OBSERVATIONS = 10_000
MAX_GRID_SIZE = 21
MIN_GRID_SIZE = 5
MAX_PLANNING_AREA_KM2 = 2_500
MAX_PLANNING_SIDE_KM = 80
MAX_CANDIDATE_COUNT = 5
MIN_CANDIDATE_COUNT = 3
MAX_MAP_POINTS = 500
MAX_TRACK_POINTS = 800
MAX_TERRAIN_CANDIDATES = 40
MAX_TERRAIN_TARGETS = 36
MAX_LOS_SAMPLES_PER_PATH = 2048
MAX_TERRAIN_WORK_UNITS = 100_000
MAX_PIXEL_STEP = 0.5
TERRAIN_PATH_FAILURE_REASONS = (
    "dem_missing",
    "dem_coverage_missing",
    "nodata",
    "invalid_dem",
    "elevation_unavailable",
    "work_budget_exhausted",
    "sample_limit_exhausted",
    "deadline_exhausted",
)
MAX_SCORING_TARGETS = 500
MAX_BACKHAUL_REPEATERS = 100
MAX_CONNECTION_ASSESSMENTS = 40
CONNECTION_TIME_LIMIT_SECONDS = 5.0
PLANNING_TIME_LIMIT_SECONDS = 12.0
LIGHT_SPEED_M_S = 299_792_458
DEFAULT_RADIO_FREQUENCY_MHZ = 869.0
DEFAULT_FRESNEL_CLEARANCE_FRACTION = 0.6
FRESNEL_PATH_STATUSES = (
    "geometric_los_blocked",
    "insufficient_fresnel_clearance",
    "sufficient_fresnel_clearance",
    "terrain_unavailable",
    "unassessed",
)
MAX_RF_REPEATER_PROFILES = 500
RF_ENDPOINT_FIELDS = (
    "transmit_power_dbm",
    "antenna_gain_dbi",
    "system_loss_db",
    "receiver_sensitivity_dbm",
)
RF_ENDPOINT_RANGES = {
    "transmit_power_dbm": (-100, 100),
    "antenna_gain_dbi": (-100, 100),
    "system_loss_db": (0, 200),
    "receiver_sensitivity_dbm": (-250, 100),
}
RF_FREQUENCY_MHZ_RANGE = (0.1, 100_000)
RF_DIAGNOSTIC_WARNING = (
    "Free-space link margin is a theoretical baseline, not proof of connectivity. "
    "Terrain loss, diffraction, clutter, fading, interference, antenna orientation, "
    "and other propagation effects are not modelled."
)
SURVEY_CELL_SIZE_M = 500
WEAK_RSSI_DBM = -110
WEAK_SNR_DB = -5


def is_weak_signal(rssi, snr):
    """SNR decides whether LoRa decodes; use RSSI only when SNR is missing."""
    return snr <= WEAK_SNR_DB if snr is not None else rssi <= WEAK_RSSI_DBM


UNCERTAIN_RECEPTION_RADIUS_M = 250
EARTH_EFFECTIVE_RADIUS_M = EARTH_RADIUS_M
SCORING_WEIGHTS = {
    "surveyed_weak_or_uncertain_area_access": 0.35,
    "geographic_backhaul_potential": 0.20,
    "terrain_visibility": 0.20,
    "observed_strong_reception_overlap_proxy": 0.10,
    "survey_evidence_quality": 0.10,
    "relative_candidate_elevation": 0.05,
}


class PlanningLimitError(ValueError):
    """Raised when area or grid limits would allow excessive planning work."""


class _TerrainWorkBudget:
    """Bound coordinate transforms and raster sample attempts per request."""

    def __init__(self, maximum=MAX_TERRAIN_WORK_UNITS):
        self.remaining = maximum
        # Bounded to one assessment/request; never shared across DEM updates.
        self.elevation_cell_cache = {}
        self.last_failure_status = None
        self.last_failure_reason = None

    def mark_unassessed(self, reason):
        self.last_failure_status = "unassessed"
        self.last_failure_reason = reason

    def mark_unavailable(self, reason="missing_elevation"):
        self.last_failure_status = "terrain_unavailable"
        self.last_failure_reason = reason

    def check_deadline(self, deadline):
        if deadline is not None and time.monotonic() >= deadline:
            self.mark_unassessed("deadline_exhausted")
            return False
        return True

    def charge(self, units):
        if units > self.remaining:
            self.mark_unassessed("work_budget_exhausted")
            return False
        self.remaining -= units
        return True


def validate_plan_request(document, *, max_area_km2=MAX_PLANNING_AREA_KM2, max_side_km=MAX_PLANNING_SIDE_KM):
    if not isinstance(document, dict):
        raise ValueError("Expected JSON object")
    allowed = {
        "area",
        "candidate_height_m",
        "existing_height_m",
        "max_radius_km",
        "recommendation_count",
        "grid_size",
        "score_weights",
        "radio_frequency_mhz",
        "fresnel_clearance_fraction",
        "rf_configuration",
        "include_connectivity",
    }
    if set(document) - allowed:
        raise ValueError("Request contains unsupported planning options")
    area = document.get("area")
    if not isinstance(area, dict) or set(area) != {"south", "west", "north", "east"}:
        raise ValueError("area must contain south, west, north, and east coordinates")
    values = {name: _finite_number(area.get(name)) for name in ("south", "west", "north", "east")}
    if any(isinstance(area.get(name), bool) or value is None for name, value in values.items()):
        raise ValueError("Planning area coordinates must be finite numbers")
    south, west, north, east = values["south"], values["west"], values["north"], values["east"]
    if not (-90 <= south < north <= 90 and -180 <= west < east <= 180):
        raise ValueError("Planning area coordinates are invalid; antimeridian-crossing bounds are not supported")
    center_lat, center_lon = (south + north) / 2, (west + east) / 2
    corners = [
        _local_xy(lat, lon, center_lat, center_lon)
        for lat, lon in ((south, west), (south, east), (north, west), (north, east))
    ]
    width_km = (max(x for x, _ in corners) - min(x for x, _ in corners)) / 1000
    height_km = (max(y for _, y in corners) - min(y for _, y in corners)) / 1000
    area_km2 = width_km * height_km
    if width_km > max_side_km or height_km > max_side_km or area_km2 > max_area_km2:
        raise PlanningLimitError(
            f"Planning area exceeds limits ({max_side_km} km per side and "
            f"{max_area_km2} km² maximum)"
        )

    def bounded_number(name, default, minimum, maximum):
        if isinstance(document.get(name, default), bool):
            raise ValueError(f"{name} must be a number between {minimum} and {maximum}")
        value = _finite_number(document.get(name, default))
        if value is None or not minimum <= value <= maximum:
            raise ValueError(f"{name} must be between {minimum} and {maximum}")
        return value

    candidate_height = bounded_number("candidate_height_m", 10, 0, 1000)
    existing_height = bounded_number("existing_height_m", 10, 0, 1000)
    radius = bounded_number("max_radius_km", 15, 0.5, 50)
    radio_frequency_mhz = bounded_number(
        "radio_frequency_mhz", DEFAULT_RADIO_FREQUENCY_MHZ, 0, float("inf")
    )
    frequency_hz = radio_frequency_mhz * 1_000_000
    wavelength_m = LIGHT_SPEED_M_S / frequency_hz if frequency_hz > 0 else None
    if (
        radio_frequency_mhz <= 0
        or not math.isfinite(frequency_hz)
        or wavelength_m is None
        or not math.isfinite(wavelength_m)
        or wavelength_m <= 0
    ):
        raise ValueError("radio_frequency_mhz must be a positive, representable frequency")
    fresnel_clearance_fraction = bounded_number(
        "fresnel_clearance_fraction",
        DEFAULT_FRESNEL_CLEARANCE_FRACTION,
        0,
        1,
    )
    rf_configuration = _validate_rf_configuration(document.get("rf_configuration"))
    include_connectivity = document.get("include_connectivity", False)
    if not isinstance(include_connectivity, bool):
        raise ValueError("include_connectivity must be a boolean")
    recommendation_count = document.get("recommendation_count", 5)
    if (
        isinstance(recommendation_count, bool)
        or not isinstance(recommendation_count, int)
        or not MIN_CANDIDATE_COUNT <= recommendation_count <= MAX_CANDIDATE_COUNT
    ):
        raise ValueError(
            f"recommendation_count must be an integer between {MIN_CANDIDATE_COUNT} and {MAX_CANDIDATE_COUNT}"
        )
    grid_size = document.get("grid_size", 15)
    if (
        isinstance(grid_size, bool)
        or not isinstance(grid_size, int)
        or not MIN_GRID_SIZE <= grid_size <= MAX_GRID_SIZE
        or grid_size % 2 == 0
    ):
        raise ValueError(f"grid_size must be an odd integer between {MIN_GRID_SIZE} and {MAX_GRID_SIZE}")
    score_weights = dict(SCORING_WEIGHTS)
    supplied_weights = document.get("score_weights")
    if supplied_weights is not None:
        if not isinstance(supplied_weights, dict) or set(supplied_weights) - set(SCORING_WEIGHTS):
            raise ValueError("score_weights must be an object containing supported score factors")
        for name, raw_value in supplied_weights.items():
            if isinstance(raw_value, bool):
                raise ValueError(f"score_weights.{name} must be between 0 and 1")
            value = _finite_number(raw_value)
            if value is None or not 0 <= value <= 1:
                raise ValueError(f"score_weights.{name} must be between 0 and 1")
            score_weights[name] = value
        weight_total = sum(score_weights.values())
        if weight_total <= 0:
            raise ValueError("At least one score weight must be greater than zero")
        score_weights = {name: value / weight_total for name, value in score_weights.items()}
    return {
        "area": {"south": south, "west": west, "north": north, "east": east},
        "candidate_height_m": candidate_height,
        "existing_height_m": existing_height,
        "max_radius_km": radius,
        "recommendation_count": recommendation_count,
        "grid_size": grid_size,
        "area_width_km": width_km,
        "area_height_km": height_km,
        "area_km2": area_km2,
        "score_weights": score_weights,
        "radio_frequency_mhz": radio_frequency_mhz,
        "radio_frequency_source": (
            "request" if "radio_frequency_mhz" in document else "default_modelling_assumption"
        ),
        "fresnel_clearance_fraction": fresnel_clearance_fraction,
        "fresnel_clearance_fraction_source": (
            "request"
            if "fresnel_clearance_fraction" in document
            else "default_engineering_screening_criterion"
        ),
        "rf_configuration": rf_configuration,
        "include_connectivity": include_connectivity,
    }


def _validate_rf_endpoint_profile(profile, name):
    if profile is None:
        profile = {}
    if not isinstance(profile, dict) or set(profile) - set(RF_ENDPOINT_FIELDS):
        raise ValueError(f"{name} must contain only supported RF endpoint parameters")
    values = {}
    missing = []
    for field in RF_ENDPOINT_FIELDS:
        if field not in profile:
            missing.append(field)
            continue
        raw_value = profile[field]
        value = _finite_number(raw_value)
        minimum, maximum = RF_ENDPOINT_RANGES[field]
        if (
            isinstance(raw_value, bool)
            or value is None
            or not minimum <= value <= maximum
        ):
            raise ValueError(
                f"{name}.{field} must be finite and between {minimum} and {maximum}"
            )
        values[field] = value
    return {"values": values, "missing_parameters": missing}


def _validate_rf_configuration(configuration):
    if configuration is None:
        return None
    allowed = {"frequency_mhz", "candidate", "existing_repeaters"}
    if not isinstance(configuration, dict) or set(configuration) - allowed:
        raise ValueError("rf_configuration must contain supported RF settings")

    frequency_mhz = None
    if "frequency_mhz" in configuration:
        raw_frequency = configuration["frequency_mhz"]
        frequency_mhz = _finite_number(raw_frequency)
        minimum, maximum = RF_FREQUENCY_MHZ_RANGE
        if (
            isinstance(raw_frequency, bool)
            or frequency_mhz is None
            or not minimum <= frequency_mhz <= maximum
        ):
            raise ValueError(
                f"rf_configuration.frequency_mhz must be between {minimum} and {maximum} MHz"
            )

    candidate = _validate_rf_endpoint_profile(
        configuration.get("candidate"), "rf_configuration.candidate"
    )
    existing_repeaters = configuration.get("existing_repeaters", {})
    if not isinstance(existing_repeaters, dict):
        raise ValueError("rf_configuration.existing_repeaters must be an object")
    if len(existing_repeaters) > MAX_RF_REPEATER_PROFILES:
        raise ValueError(
            f"rf_configuration supports at most {MAX_RF_REPEATER_PROFILES} repeater profiles"
        )
    repeater_profiles = {}
    for public_key, profile in existing_repeaters.items():
        if not isinstance(public_key, str) or not public_key or len(public_key) > 160:
            raise ValueError("RF repeater profile keys must be non-empty strings of at most 160 characters")
        repeater_profiles[public_key] = _validate_rf_endpoint_profile(
            profile, "rf_configuration.existing_repeaters profile"
        )
    return {
        "frequency_mhz": frequency_mhz,
        "candidate": candidate,
        "existing_repeaters": repeater_profiles,
    }


def _inside_area(lat, lon, area):
    return area["south"] <= lat <= area["north"] and area["west"] <= lon <= area["east"]


def _row_position(row):
    lat, lon = _finite_number(row.get("lat")), _finite_number(row.get("lon"))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


def _parse_time(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _point_in_cell(lat, lon, origin_lat, origin_lon):
    x, y = _local_xy(lat, lon, origin_lat, origin_lon)
    return math.floor(x / SURVEY_CELL_SIZE_M), math.floor(y / SURVEY_CELL_SIZE_M)


def _sample_evenly(values, maximum):
    if len(values) <= maximum:
        return values
    if maximum <= 1:
        return values[:maximum]
    return [values[round(index * (len(values) - 1) / (maximum - 1))] for index in range(maximum)]


def _survey_summary(track_by_session):
    total_distance_km = 0.0
    durations = []
    for session, points in track_by_session.items():
        points.sort(key=lambda point: point["order"])
        total_distance_km += sum(
            distance_km(first["lat"], first["lon"], second["lat"], second["lon"])
            for first, second in zip(points, points[1:])
        )
        times = [point["time"] for point in points if point["time"] is not None]
        if len(times) >= 2:
            durations.append(max(times) - min(times))
    return {
        "track_sessions": len(track_by_session),
        "route_distance_km": total_distance_km,
        "survey_duration_seconds": sum(durations) if durations else None,
        "duration_sessions": len(durations),
        "track_sample_count": sum(len(points) for points in track_by_session.values()),
    }


def _identify(row, position, index, matcher):
    if matcher is None:
        return classify(row.get("payload_hex"), index)
    return matcher.classify(row.get("payload_hex"), *position)


def summarize_observed_repeaters(rows, directory, area, *, scan_capped=False, matcher=None, max_repeaters=50):
    """Summarise unique last-hop route matches inside the planning rectangle.

    Uses the same hash classifier and observation signature as planning evidence.
    Matches are probabilistic; no transmitter identity or activity is verified.
    """
    index = build_index(directory)
    by_key = {row.get("public_key"): row for row in directory}
    seen = set()
    counts = {}
    ambiguous = unmatched = invalid = duplicate = 0
    scanned = 0
    for row in rows:
        if row.get("kind") != "packet":
            continue
        scanned += 1
        position = _row_position(row)
        if position is None or not _inside_area(*position, area):
            continue
        rssi = _finite_number(row.get("rssi"))
        if rssi is None or not -200 <= rssi <= 20:
            invalid += 1
            continue
        lat, lon = position
        signature = (row.get("session_id"), row.get("ts"), round(lat, 6),
                     round(lon, 6), round(rssi, 2),
                     (row.get("payload_hex") or "").lower(), row.get("node_id"))
        if signature in seen:
            duplicate += 1
            continue
        seen.add(signature)
        identity = _identify(row, position, index, matcher)
        key = identity.get("repeater_key")
        if identity.get("evidence") in ("ambiguous", "possible"):
            ambiguous += 1
        elif key and key in by_key:
            item = counts.setdefault(key, {"observations": 0, "sessions": set()})
            item["observations"] += 1
            if row.get("session_id") is not None:
                item["sessions"].add(str(row["session_id"]))
        else:
            unmatched += 1
    observed = [
        {"public_key": key, "name": str(by_key[key].get("name") or "Unnamed repeater"),
         "unique_last_hop_observations": item["observations"],
         "survey_sessions": len(item["sessions"]),
         "evidence_status": "probabilistic_unique_last_hop_hash"}
        for key, item in counts.items()
    ]
    observed.sort(key=lambda item: (-item["unique_last_hop_observations"],
                                    -item["survey_sessions"], item["public_key"]))
    return {
        "status": "partial" if scan_capped else "available_for_scanned_batch",
        "scan_capped": bool(scan_capped), "packet_rows_scanned": scanned,
        "unique_matched_repeater_count": len(observed),
        "ambiguous_observations": ambiguous, "unmatched_observations": unmatched,
        "invalid_receptions": invalid, "duplicate_observations": duplicate,
        "repeaters": observed[:max_repeaters], "omitted_repeater_count": max(0, len(observed)-max_repeaters),
        "note": "Unique last-hop route-hash matches are probabilistic, not verified RF transmitters or proof of current repeater activity. Missing evidence is not proof of inactivity."
    }


def collect_planning_evidence(rows, directory, area, *, matcher=None):
    """Build bounded map/evidence layers without treating route hashes as identity."""
    origin_lat = (area["south"] + area["north"]) / 2
    origin_lon = (area["west"] + area["east"]) / 2
    index = build_index(directory)
    seen = set()
    receptions = []
    tracks = []
    track_by_session = {}
    diagnostics = {
        "invalid_gps": 0,
        "invalid_rssi": 0,
        "ambiguous_route_hash": 0,
        "unique_last_hop_matches": 0,
        "unmatched_route": 0,
        "duplicates": 0,
    }
    for order, row in enumerate(rows):
        row = dict(row)
        position = _row_position(row)
        if position is None:
            diagnostics["invalid_gps"] += 1
            continue
        lat, lon = position
        if not _inside_area(lat, lon, area):
            continue
        session_id = row.get("session_id")
        if row.get("kind") == "track":
            point = {
                "lat": lat,
                "lon": lon,
                "session": session_id,
                "ts": row.get("ts"),
                "order": order,
                "time": _parse_time(row.get("ts")),
            }
            tracks.append(point)
            track_by_session.setdefault(session_id, []).append(point)
            continue
        if row.get("kind") != "packet":
            continue
        rssi = _finite_number(row.get("rssi"))
        if rssi is None or not -200 <= rssi <= 20:
            diagnostics["invalid_rssi"] += 1
            continue
        snr = _finite_number(row.get("snr"))
        signature = (
            session_id, row.get("ts"), round(lat, 6), round(lon, 6),
            round(rssi, 2), (row.get("payload_hex") or "").lower(), row.get("node_id"),
        )
        if signature in seen:
            diagnostics["duplicates"] += 1
            continue
        seen.add(signature)
        identity = _identify(row, position, index, matcher)
        if identity["evidence"] in ("ambiguous", "possible"):
            diagnostics["ambiguous_route_hash"] += 1
        elif identity["repeater_key"]:
            diagnostics["unique_last_hop_matches"] += 1
        else:
            diagnostics["unmatched_route"] += 1
        receptions.append({
            "lat": lat,
            "lon": lon,
            "rssi": rssi,
            "snr": snr,
            "session": session_id,
            "ts": row.get("ts"),
            "route_evidence": identity["evidence"],
            "weak": is_weak_signal(rssi, snr),
        })

    cells = {}
    for point in tracks:
        key = _point_in_cell(point["lat"], point["lon"], origin_lat, origin_lon)
        cell = cells.setdefault(key, {"track_count": 0, "sessions": set(), "packets": [], "track_points": []})
        cell["track_count"] += 1
        cell["sessions"].add(point["session"])
        cell["track_points"].append(point)
    for point in receptions:
        key = _point_in_cell(point["lat"], point["lon"], origin_lat, origin_lon)
        cell = cells.setdefault(key, {"track_count": 0, "sessions": set(), "packets": [], "track_points": []})
        cell["packets"].append(point)

    targets = []
    weak_cells = 0
    uncertain_cells = 0
    for key, cell in cells.items():
        packets = cell["packets"]
        if packets:
            mean_rssi = sum(point["rssi"] for point in packets) / len(packets)
            valid_snr = [point["snr"] for point in packets if point["snr"] is not None]
            mean_snr = sum(valid_snr) / len(valid_snr) if valid_snr else None
            weak = is_weak_signal(mean_rssi, mean_snr)
            category = "weak_receptions" if weak else "received_packets"
            if weak:
                weak_cells += 1
            center_x = (key[0] + 0.5) * SURVEY_CELL_SIZE_M
            center_y = (key[1] + 0.5) * SURVEY_CELL_SIZE_M
            lat, lon = _lat_lon_from_local(center_x, center_y, origin_lat, origin_lon)
            if weak:
                targets.append({
                    "lat": lat, "lon": lon, "category": "weak",
                    "weight": 1.0, "reception_count": len(packets),
                    "survey_sessions": len(cell["sessions"]),
                })
        elif cell["track_points"]:
            uncertain_cells += 1
            center_x = (key[0] + 0.5) * SURVEY_CELL_SIZE_M
            center_y = (key[1] + 0.5) * SURVEY_CELL_SIZE_M
            lat, lon = _lat_lon_from_local(center_x, center_y, origin_lat, origin_lon)
            targets.append({
                "lat": lat, "lon": lon, "category": "uncertain_survey",
                "weight": 0.35, "reception_count": 0,
                "survey_sessions": len(cell["sessions"]),
            })

    summary = _survey_summary(track_by_session)
    summary["track_samples_per_km"] = (
        summary["track_sample_count"] / summary["route_distance_km"]
        if summary["route_distance_km"] > 0 else None
    )
    summary["receptions_per_track_km"] = (
        len(receptions) / summary["route_distance_km"]
        if summary["route_distance_km"] > 0 else None
    )
    unique_cells = len(cells)
    session_quality = min(1.0, summary["track_sessions"] / 3) if summary["track_sessions"] else 0
    spatial_quality = min(1.0, unique_cells / 12) if unique_cells else 0
    duration_quality = (
        min(1.0, summary["survey_duration_seconds"] / 1800)
        if summary["survey_duration_seconds"] is not None else 0.5
    )
    evidence_quality = 100 * session_quality * spatial_quality * duration_quality
    targets = _sample_evenly(targets, MAX_SCORING_TARGETS)
    return {
        "receptions": _sample_evenly(receptions, MAX_MAP_POINTS),
        "tracks": _sample_evenly(tracks, MAX_TRACK_POINTS),
        "targets": targets,
        "track_by_session": track_by_session,
        "diagnostics": diagnostics,
        "survey": {
            **summary,
            "unique_survey_cells": unique_cells,
            "weak_reception_cells": weak_cells,
            "surveyed_uncertain_cells": uncertain_cells,
            "packet_reception_count": len(receptions),
            "evidence_quality_score": evidence_quality,
            "duration_quality_is_estimated": summary["survey_duration_seconds"] is None,
        },
        "evidence_note": (
            "Packet markers mean a packet was received at that recorded location. "
            "No packet at a surveyed point is uncertain survey evidence, not proof of a dead zone. "
            "Last-hop hash matches are probabilistic route evidence, not confirmed transmitter identity."
        ),
    }


def _lat_lon_from_local(x, y, origin_lat, origin_lon):
    scale = math.cos(math.radians(origin_lat))
    lat = origin_lat + math.degrees(y / EARTH_RADIUS_M)
    lon = origin_lon + math.degrees(x / (EARTH_RADIUS_M * max(abs(scale), 1e-6)))
    return lat, lon


def _candidate_grid(request):
    area = request["area"]
    origin_lat = (area["south"] + area["north"]) / 2
    origin_lon = (area["west"] + area["east"]) / 2
    southwest = _local_xy(area["south"], area["west"], origin_lat, origin_lon)
    northeast = _local_xy(area["north"], area["east"], origin_lat, origin_lon)
    west_x, south_y = southwest
    east_x, north_y = northeast
    size = request["grid_size"]
    xs = [west_x + (east_x - west_x) * index / (size - 1) for index in range(size)]
    ys = [south_y + (north_y - south_y) * index / (size - 1) for index in range(size)]
    return [
        {
            "lat": _lat_lon_from_local(x, y, origin_lat, origin_lon)[0],
            "lon": _lat_lon_from_local(x, y, origin_lat, origin_lon)[1],
            "_x": x,
            "_y": y,
        }
        for y in ys for x in xs
    ]


def _valid_directory_positions(directory, area, radius_km, *, centre=None, limit=MAX_BACKHAUL_REPEATERS):
    """Repeaters with a usable position, nearest to the centre first."""
    valid = []
    center_lat, center_lon = centre or (
        (area["south"] + area["north"]) / 2, (area["west"] + area["east"]) / 2)
    for repeater in directory:
        lat, lon = _finite_number(repeater.get("lat")), _finite_number(repeater.get("lon"))
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        if distance_km(lat, lon, center_lat, center_lon) <= radius_km + 60:
            valid.append({"lat": lat, "lon": lon, "name": repeater["name"], "public_key": repeater["public_key"]})
    valid.sort(
        key=lambda repeater: distance_km(
            repeater["lat"], repeater["lon"], center_lat, center_lon
        )
    )
    return valid[:limit]


def _relative_proximity_score(distance, radius):
    return max(0.0, min(100.0, 100 * (1 - distance / radius)))


def _base_candidate_score(candidate, targets, strong_receptions, repeaters, request, evidence_quality):
    radius = request["max_radius_km"]
    total_weight = sum(target["weight"] for target in targets)
    covered_weight = 0.0
    for target in targets:
        distance = distance_km(candidate["lat"], candidate["lon"], target["lat"], target["lon"])
        if distance <= radius:
            covered_weight += target["weight"] * (1 - 0.5 * distance / radius)
    improvement = 100 * covered_weight / total_weight if total_weight else 0.0

    links = sorted(
        [
            (
                distance_km(candidate["lat"], candidate["lon"], repeater["lat"], repeater["lon"]),
                repeater,
            )
            for repeater in repeaters
        ],
        key=lambda item: item[0],
    )
    in_range = [(distance, repeater) for distance, repeater in links if distance <= radius]
    backhaul_distance = in_range[0][0] if in_range else None
    backhaul_geographic = _relative_proximity_score(backhaul_distance, radius) if backhaul_distance is not None else 0.0

    near_strong = sum(
        1 for point in strong_receptions
        if distance_km(candidate["lat"], candidate["lon"], point["lat"], point["lon"]) <= 1.0
    )
    overlap = max(0.0, 100.0 - min(100.0, near_strong * 20))
    breakdown = {
        "surveyed_weak_or_uncertain_area_access": improvement,
        "geographic_backhaul_potential": backhaul_geographic,
        "terrain_visibility": None,
        "observed_strong_reception_overlap_proxy": overlap,
        "survey_evidence_quality": evidence_quality,
        "relative_candidate_elevation": None,
    }
    available = [
        (name, weight) for name, weight in request["score_weights"].items()
        if breakdown[name] is not None
    ]
    score = sum(breakdown[name] * weight for name, weight in available) / sum(weight for _, weight in available)
    return {
        **{key: value for key, value in candidate.items() if not key.startswith("_")},
        "score": score,
        "score_type": "heuristic planning priority, not a probability",
        "score_breakdown": breakdown,
        "score_weights": dict(request["score_weights"]),
        "nearest_existing_repeater_km": backhaul_distance,
        "geographic_backhaul_available": bool(in_range),
        "terrain_assessed": False,
        "terrain_visibility_assessed_weight_fraction": None,
        "terrain_visibility_targets": [],
        "fresnel_target_path_counts": _new_fresnel_path_counts(),
        "fresnel_target_paths": [],
        "fresnel_backhaul_path_counts": _new_fresnel_path_counts(),
        "fresnel_backhaul_paths": [],
        "warnings": [],
        "_base_rank": score,
        "_backhaul_repeater_public_keys": (
            [
                repeater.get("public_key", "").lower()
                for _, repeater in in_range
                if (
                    isinstance(repeater.get("public_key"), str)
                    and len(repeater["public_key"]) == 64
                    and all(
                        character in "0123456789abcdefABCDEF"
                        for character in repeater["public_key"]
                    )
                )
            ]
            if request.get("include_connectivity", False)
            else []
        ),
    }


def _path_coordinates(first, second, fractions):
    return [
        (
            first[0] + (second[0] - first[0]) * fraction,
            first[1] + (second[1] - first[1]) * fraction,
        )
        for fraction in fractions
    ]


def _pixel_coordinates(dataset, first, second, fractions):
    from rasterio.errors import RasterioError
    from rasterio.warp import transform

    points = _path_coordinates(first, second, fractions)
    try:
        eastings, northings = transform(
            "EPSG:4326",
            dataset.crs,
            [point[1] for point in points],
            [point[0] for point in points],
        )
        inverse = ~dataset.transform
        from rf_native import geometry_pixels
        pixels = geometry_pixels(inverse, eastings, northings)
    except (RasterioError, ValueError, TypeError, ZeroDivisionError):
        return None
    if any(not (math.isfinite(col) and math.isfinite(row)) for col, row in pixels):
        return None
    return pixels


def _los_sampling_fractions(datasets, first, second, budget, deadline=None):
    """Return bounded path samples no more than half a DEM pixel apart.

    Pixel coordinates are calculated using each raster's CRS and full affine
    transform, so cell dimensions, rotation, and path direction affect spacing.
    The route itself remains the existing linear interpolation in latitude and
    longitude. Curvature is applied separately to the Earth-referenced ray.
    """
    sample_limit = getattr(budget, "path_sample_limit", MAX_LOS_SAMPLES_PER_PATH)
    if not datasets:
        budget.mark_unavailable("dem_missing")
        return None

    if not budget.check_deadline(deadline):
        return None
    coarse_fractions = [index / 4 for index in range(5)]
    if not budget.charge(len(coarse_fractions) * len(datasets)):
        return None

    grids = []
    for dataset in datasets:
        if not budget.check_deadline(deadline):
            return None
        if getattr(dataset, "crs", None) is None:
            continue
        pixels = _pixel_coordinates(dataset, first, second, coarse_fractions)
        if not budget.check_deadline(deadline):
            return None
        if pixels is None:
            continue
        columns = [pixel[0] for pixel in pixels]
        rows = [pixel[1] for pixel in pixels]
        if (
            max(columns) < 0
            or min(columns) > dataset.width
            or max(rows) < 0
            or min(rows) > dataset.height
        ):
            continue
        grids.append(dataset)

    if not grids:
        budget.mark_unavailable("dem_coverage_missing")
        return None

    fractions = set(coarse_fractions)
    if not budget.charge(len(coarse_fractions) * len(grids)):
        return None
    for dataset in grids:
        if not budget.check_deadline(deadline):
            return None
        pixels = _pixel_coordinates(dataset, first, second, coarse_fractions)
        if not budget.check_deadline(deadline):
            return None
        if pixels is None:
            budget.mark_unavailable("invalid_dem")
            return None
        for index, (start, end) in enumerate(zip(pixels, pixels[1:])):
            if not budget.check_deadline(deadline):
                return None
            pixel_delta = max(
                abs(end[0] - start[0]),
                abs(end[1] - start[1]),
            )
            intervals = max(1, math.ceil(pixel_delta / MAX_PIXEL_STEP))
            if not budget.charge(intervals):
                return None
            start_fraction = coarse_fractions[index]
            end_fraction = coarse_fractions[index + 1]
            for step in range(1, intervals):
                if not budget.check_deadline(deadline):
                    return None
                fractions.add(
                    start_fraction
                    + (end_fraction - start_fraction) * step / intervals
                )
                if len(fractions) > sample_limit:
                    budget.mark_unassessed("sample_limit_exhausted")
                    return None

    while True:
        if len(fractions) > sample_limit:
            budget.mark_unassessed("sample_limit_exhausted")
            return None
        if not budget.check_deadline(deadline):
            return None
        ordered = sorted(fractions)
        if not budget.charge(len(ordered) * len(grids)):
            return None

        additions = set()
        for dataset in grids:
            if not budget.check_deadline(deadline):
                return None
            pixels = _pixel_coordinates(dataset, first, second, ordered)
            if not budget.check_deadline(deadline):
                return None
            if pixels is None:
                budget.mark_unavailable("invalid_dem")
                return None
            for index, (start, end) in enumerate(zip(pixels, pixels[1:])):
                if not budget.check_deadline(deadline):
                    return None
                if max(
                    abs(end[0] - start[0]),
                    abs(end[1] - start[1]),
                ) > MAX_PIXEL_STEP + 1e-9:
                    addition = (ordered[index] + ordered[index + 1]) / 2
                    if addition not in fractions:
                        additions.add(addition)
                        if len(fractions) + len(additions) > sample_limit:
                            budget.mark_unassessed("sample_limit_exhausted")
                            return None

        if not additions:
            return ordered
        fractions.update(additions)


def _sample_path_elevations(datasets, points, *, budget=None, deadline=None):
    """Sample each point from the first covering, finite, non-nodata raster."""
    from rasterio.errors import RasterioError
    from rasterio.warp import transform

    active_budget = budget or _TerrainWorkBudget()
    elevations = [None] * len(points)
    covered = set()
    nodata = set()
    cache = getattr(active_budget, "elevation_cell_cache", None)
    for dataset in datasets:
        if not active_budget.check_deadline(deadline):
            return elevations
        if getattr(dataset, "crs", None) is None:
            continue
        unresolved = [
            index for index, elevation in enumerate(elevations)
            if elevation is None
        ]
        if not unresolved:
            break
        try:
            eastings, northings = transform(
                "EPSG:4326",
                dataset.crs,
                [points[index][1] for index in unresolved],
                [points[index][0] for index in unresolved],
            )
            if not active_budget.check_deadline(deadline):
                return elevations
            inside = []
            inverse = ~dataset.transform
            for index, x, y in zip(unresolved, eastings, northings):
                if not active_budget.check_deadline(deadline):
                    return elevations
                if not (math.isfinite(x) and math.isfinite(y)):
                    continue
                col, row = inverse @ (x, y)
                col, row = math.floor(col), math.floor(row)
                if 0 <= row < dataset.height and 0 <= col < dataset.width:
                    inside.append((index, x, y, row, col))
                    covered.add(index)
            if not inside:
                continue
            misses = {}
            for index, x, y, row, col in inside:
                key = (id(dataset), row, col)
                if cache is not None and key in cache:
                    value = cache[key]
                    if value is None:
                        nodata.add(index)
                    else:
                        elevations[index] = value
                else:
                    misses.setdefault(key, (x, y, []))[2].append(index)
            for (key, (_, _, indices)), sample in zip(
                misses.items(),
                sample_missed_cells(dataset, misses, active_budget),
            ):
                if not active_budget.check_deadline(deadline):
                    return elevations
                value = _finite_number(sample)
                if value is None or (
                    dataset.nodata is not None and value == dataset.nodata
                ):
                    value = None
                    nodata.update(indices)
                else:
                    for index in indices:
                        elevations[index] = value
                if cache is not None and len(cache) < 32768:
                    cache[key] = value
        except (RasterioError, ValueError, TypeError, IndexError, ZeroDivisionError):
            continue
    unresolved = [index for index, value in enumerate(elevations) if value is None]
    if unresolved and active_budget.last_failure_status != "unassessed":
        if nodata.intersection(unresolved):
            active_budget.mark_unavailable("nodata")
        elif not covered.intersection(unresolved):
            active_budget.mark_unavailable("dem_coverage_missing")
        else:
            active_budget.mark_unavailable("elevation_unavailable")
    return elevations


def _sample_candidate_elevation(datasets, latitude, longitude, budget, deadline):
    for dataset in datasets:
        if not budget.check_deadline(deadline):
            return None
        elevation = _sample_elevation([dataset], latitude, longitude)
        if not budget.check_deadline(deadline):
            return None
        if elevation is not None:
            return elevation
    return None


def _fresnel_radius_m(distance_m, fraction, frequency_mhz):
    frequency_hz = frequency_mhz * 1_000_000
    wavelength_m = LIGHT_SPEED_M_S / frequency_hz
    d1 = distance_m * fraction
    d2 = distance_m * (1 - fraction)
    return math.sqrt(wavelength_m * d1 * d2 / (d1 + d2))


def _unassessed_los_analysis(budget):
    return {
        "geometric_los": None,
        "fresnel_status": (
            "unassessed"
            if budget.last_failure_status == "unassessed"
            else "terrain_unavailable"
        ),
        "minimum_fresnel_clearance_m": None,
        "minimum_fresnel_clearance_ratio": None,
        "terrain_failure_reason": budget.last_failure_reason,
    }


def _evaluate_sampled_los_profile(
    first, second, fractions, elevations, first_height, second_height,
    radio_frequency_mhz, fresnel_clearance_fraction, calculate_fresnel,
    active_budget, deadline,
):
    """Numerical-only phase after ordered DEM sampling and budget charging.

    No DEM handles or mutable sampling cache are accessed here. Keep deadline
    semantics identical to the sequential reference until a later batch phase.
    """
    distance_m = distance_km(first[0], first[1], second[0], second[1]) * 1000
    first_elevation, second_elevation = elevations[0], elevations[-1]
    curvature_radius = EARTH_EFFECTIVE_RADIUS_M
    import os
    if os.environ.get("RF_PROPAGATION_MODEL") == "crc_p1812" and calculate_fresnel:
        from crc_propagation import basic_loss
        if not active_budget.check_deadline(deadline):
            return _unassessed_los_analysis(active_budget)
        result = _bullington_profile(fractions, elevations, distance_m, first_height,
                                    second_height, radio_frequency_mhz,
                                    fresnel_clearance_fraction, curvature_radius) if distance_m > 0 else {}
        loss = basic_loss(first, second, fractions, elevations, distance_m,
                          first_height, second_height, radio_frequency_mhz)
        if not active_budget.check_deadline(deadline):
            return _unassessed_los_analysis(active_budget)
        result.pop("diffraction_loss_db", None)
        if loss is None:
            return dict(geometric_los=None, fresnel_status="unassessed",
                        minimum_fresnel_clearance_m=None, minimum_fresnel_clearance_ratio=None,
                        terrain_failure_reason="crc_profile_outside_supported_range")
        result["basic_transmission_loss_db"] = loss
        return result
    # Opt-in basic Bullington diffraction (ITU-R P.526), not delta-Bullington.
    import os
    if os.environ.get("RF_PROPAGATION_MODEL") == "bullington" and calculate_fresnel and distance_m > 0:
        if not active_budget.check_deadline(deadline):
            return _unassessed_los_analysis(active_budget)
        result = _bullington_profile(fractions, elevations, distance_m, first_height,
                                    second_height, radio_frequency_mhz,
                                    fresnel_clearance_fraction, curvature_radius)
        if not active_budget.check_deadline(deadline):
            return _unassessed_los_analysis(active_budget)
        return result
    # Stage 2: optional native numerical kernel. The default remains the
    # reference Python implementation until equivalence and Docker validation.
    from rf_native import native_los_profile
    native_result = native_los_profile(
        fractions, elevations, distance_m, first_height, second_height,
        radio_frequency_mhz, fresnel_clearance_fraction, calculate_fresnel,
        curvature_radius, active_budget, deadline,
    )
    if native_result is not None:
        return native_result
    minimum_clearance_m = None
    minimum_clearance_ratio = None
    for fraction, terrain in zip(fractions[1:-1], elevations[1:-1]):
        if not active_budget.check_deadline(deadline):
            return _unassessed_los_analysis(active_budget)
        line_height = first_elevation + first_height + (
            second_elevation + second_height - first_elevation - first_height
        ) * fraction
        curvature_drop = (
            distance_m * fraction * distance_m * (1 - fraction)
            / (2 * curvature_radius)
        )
        if terrain > line_height - curvature_drop:
            return {
                "geometric_los": False,
                "fresnel_status": "geometric_los_blocked",
                "minimum_fresnel_clearance_m": None,
                "minimum_fresnel_clearance_ratio": None,
                "terrain_failure_reason": None,
            }
        clearance_m = line_height - curvature_drop - terrain
        if not calculate_fresnel or distance_m <= 0:
            continue
        radius_m = _fresnel_radius_m(distance_m, fraction, radio_frequency_mhz)
        if radius_m > 0:
            clearance_ratio = clearance_m / radius_m
            if minimum_clearance_m is None or clearance_m < minimum_clearance_m:
                minimum_clearance_m = clearance_m
            if (
                minimum_clearance_ratio is None
                or clearance_ratio < minimum_clearance_ratio
            ):
                minimum_clearance_ratio = clearance_ratio
    if not active_budget.check_deadline(deadline):
        return _unassessed_los_analysis(active_budget)
    if minimum_clearance_ratio is None:
        fresnel_status = "unassessed"
    elif minimum_clearance_ratio >= fresnel_clearance_fraction:
        fresnel_status = "sufficient_fresnel_clearance"
    else:
        fresnel_status = "insufficient_fresnel_clearance"
    return {
        "geometric_los": True,
        "fresnel_status": fresnel_status,
        "minimum_fresnel_clearance_m": minimum_clearance_m,
        "minimum_fresnel_clearance_ratio": minimum_clearance_ratio,
        "terrain_failure_reason": None,
    }


import os


def _los_analysis(
    datasets,
    first,
    second,
    first_height,
    second_height,
    *,
    radio_frequency_mhz=DEFAULT_RADIO_FREQUENCY_MHZ,
    fresnel_clearance_fraction=DEFAULT_FRESNEL_CLEARANCE_FRACTION,
    calculate_fresnel=True,
    budget=None,
    deadline=None,
):
    """Assess geometric LOS and first-zone clearance in one bounded DEM pass.

    Antenna heights are above endpoint ground, the path is linearly interpolated
    in latitude/longitude, and Earth curvature uses the true mean radius (k=1).
    Fresnel clearance is a geometric screening criterion, not a link prediction.
    """
    active_budget = budget or _TerrainWorkBudget()
    active_budget.last_failure_status = None
    active_budget.last_failure_reason = None
    if not active_budget.check_deadline(deadline):
        return _unassessed_los_analysis(active_budget)
    try:
        first = tuple(first)
        second = tuple(second)
    except TypeError:
        active_budget.mark_unavailable("invalid_input")
        return _unassessed_los_analysis(active_budget)
    if len(first) != 2 or len(second) != 2:
        active_budget.mark_unavailable("invalid_input")
        return _unassessed_los_analysis(active_budget)
    first = tuple(_finite_number(value) for value in first)
    second = tuple(_finite_number(value) for value in second)
    if (
        any(value is None for value in (*first, *second))
        or not (-90 <= first[0] <= 90 and -180 <= first[1] <= 180)
        or not (-90 <= second[0] <= 90 and -180 <= second[1] <= 180)
        or not all(
            isinstance(height, (int, float))
            and not isinstance(height, bool)
            and math.isfinite(height)
            and height >= 0
            for height in (first_height, second_height)
        )
    ):
        active_budget.mark_unavailable("invalid_input")
        return _unassessed_los_analysis(active_budget)
    if (
        not isinstance(radio_frequency_mhz, (int, float))
        or isinstance(radio_frequency_mhz, bool)
        or not math.isfinite(radio_frequency_mhz)
        or radio_frequency_mhz <= 0
        or not isinstance(fresnel_clearance_fraction, (int, float))
        or isinstance(fresnel_clearance_fraction, bool)
        or not math.isfinite(fresnel_clearance_fraction)
        or not 0 <= fresnel_clearance_fraction <= 1
    ):
        active_budget.mark_unassessed("invalid_fresnel_configuration")
        return _unassessed_los_analysis(active_budget)
    frequency_hz = radio_frequency_mhz * 1_000_000
    if not math.isfinite(frequency_hz) or frequency_hz <= 0:
        active_budget.mark_unassessed("invalid_fresnel_configuration")
        return _unassessed_los_analysis(active_budget)

    # Native point routing is opt-in. Geometric-only calls retain legacy sampling.
    if os.environ.get("RF_CRC_ENGINE") == "full" and calculate_fresnel:
        from crc_engine_config import native_point_profile
        native = native_point_profile(first, second, first_height, second_height,
                                      radio_frequency_mhz, active_budget, deadline)
        if native is None:
            return _unassessed_los_analysis(active_budget)
        loss, elevations = native
        fractions = [i / (len(elevations) - 1) for i in range(len(elevations))]
        result = _bullington_profile(fractions, elevations,
                                    distance_km(*first, *second) * 1000,
                                    first_height, second_height, radio_frequency_mhz,
                                    fresnel_clearance_fraction, EARTH_EFFECTIVE_RADIUS_M)
        result.pop("diffraction_loss_db", None)
        result["basic_transmission_loss_db"] = loss
        if not active_budget.check_deadline(deadline):
            return _unassessed_los_analysis(active_budget)
        return result

    # C3 may attach a bounded cache shared only by options in this request.
    # Heights and radio settings do not affect the sampled ground profile.
    profile_cache = getattr(active_budget, "c3_profile_cache", None)
    key = (tuple(id(ds) for ds in datasets), first, second)
    cached = profile_cache.get(key) if profile_cache is not None else None
    if cached is not None:
        fractions, elevations, cost = cached
        # Replay the original logical work charge. If insufficient, execute
        # the original path so partial charges and failure reasons stay intact.
        # CRC mode reuses sampled terrain without repeating raster work.
        # Retain a bounded charge for processing the cached profile.
        cached_cost = (
            len(fractions)
            if os.environ.get("RF_PROPAGATION_MODEL") == "crc_p1812"
            else cost
        )
        if cached_cost <= active_budget.remaining:
            if not active_budget.check_deadline(deadline):
                return _unassessed_los_analysis(active_budget)
            active_budget.charge(cached_cost)
            return _evaluate_sampled_los_profile(
                first, second, fractions, elevations, first_height, second_height,
                radio_frequency_mhz, fresnel_clearance_fraction, calculate_fresnel,
                active_budget, deadline,
            )
    initial_remaining = active_budget.remaining
    fractions = _los_sampling_fractions(
        datasets, first, second, active_budget, deadline
    )
    if fractions is None:
        return _unassessed_los_analysis(active_budget)
    if len(fractions) > getattr(active_budget, "path_sample_limit", MAX_LOS_SAMPLES_PER_PATH):
        active_budget.mark_unassessed("sample_limit_exhausted")
        return _unassessed_los_analysis(active_budget)
    if not active_budget.charge(len(fractions) * len(datasets)):
        return _unassessed_los_analysis(active_budget)

    if not active_budget.check_deadline(deadline):
        return _unassessed_los_analysis(active_budget)
    points = _path_coordinates(first, second, fractions)
    elevations = _sample_path_elevations(
        datasets, points, budget=active_budget, deadline=deadline
    )
    if not active_budget.check_deadline(deadline):
        return _unassessed_los_analysis(active_budget)
    if any(elevation is None for elevation in elevations):
        if active_budget.last_failure_status != "terrain_unavailable":
            active_budget.mark_unavailable()
        return _unassessed_los_analysis(active_budget)

    if profile_cache is not None and cached is None:
        # At most 250,000 pairs of Python floats plus tuple/key overhead.
        # Never retain missing, failed or partial terrain profiles.
        count = len(fractions)
        if (len(profile_cache) < 2048 and
                profile_cache.sample_count + count <= 250_000):
            profile_cache[key] = (tuple(fractions), tuple(elevations),
                                  initial_remaining - active_budget.remaining)
            profile_cache.sample_count += count

    return _evaluate_sampled_los_profile(
        first, second, fractions, elevations, first_height, second_height,
        radio_frequency_mhz, fresnel_clearance_fraction, calculate_fresnel,
        active_budget, deadline,
    )


def _los(
    datasets, first, second, first_height, second_height, *, budget=None, deadline=None
):
    """Return geometric LOS only; a clear result is not an RF link prediction."""
    return _los_analysis(
        datasets,
        first,
        second,
        first_height,
        second_height,
        calculate_fresnel=False,
        budget=budget,
        deadline=deadline,
    )["geometric_los"]


def _fresnel_assumptions(request):
    return {
        "radio_frequency_mhz": request["radio_frequency_mhz"],
        "frequency_basis": request["radio_frequency_source"],
        "clearance_fraction": request["fresnel_clearance_fraction"],
        "clearance_fraction_basis": request["fresnel_clearance_fraction_source"],
        "interpretation": "Geometric screening criterion only; not a probability of communication.",
    }


def _rf_configuration_summary(configuration):
    if configuration is None:
        return {
            "status": "unavailable",
            "frequency_mhz": None,
            "frequency_source": None,
            "frequency_missing": True,
            "candidate_missing_parameters": list(RF_ENDPOINT_FIELDS),
            "existing_repeater_profile_count": 0,
            "existing_repeater_profiles_incomplete": 0,
            "warning": RF_DIAGNOSTIC_WARNING,
        }
    frequency_missing = configuration["frequency_mhz"] is None
    candidate_missing = list(configuration["candidate"]["missing_parameters"])
    profiles = list(configuration["existing_repeaters"].values())
    complete_profiles = sum(not profile["missing_parameters"] for profile in profiles)
    profiles_incomplete = len(profiles) - complete_profiles
    configured = (
        not frequency_missing
        and not candidate_missing
        and complete_profiles > 0
        and profiles_incomplete == 0
    )
    return {
        "status": "configured" if configured else "incomplete",
        "frequency_mhz": configuration["frequency_mhz"],
        "frequency_source": (
            "explicit_request" if configuration["frequency_mhz"] is not None else None
        ),
        "candidate_missing_parameters": candidate_missing,
        "frequency_missing": frequency_missing,
        "existing_repeater_profile_count": complete_profiles,
        "existing_repeater_profiles_incomplete": profiles_incomplete,
        "warning": RF_DIAGNOSTIC_WARNING,
    }


def _terrain_los_status(visible, failure_reason=None):
    if visible is True:
        return "terrain_clear"
    if visible is False:
        return "terrain_blocked"
    if failure_reason in (
        "work_budget_exhausted",
        "sample_limit_exhausted",
        "deadline_exhausted",
    ):
        return "unassessed"
    return "terrain_unavailable"


def _crc_connection_diagnostics(first, second, first_height, second_height,
                                key, configuration, analysis, budget, deadline):
    from coverage_screening import screen_radio_path
    def profile(entry):
        if not entry or entry['missing_parameters']:
            return None
        v = entry['values']
        return dict(transmit_power_dbm=v['transmit_power_dbm'],
                    transmit_antenna_gain_dbi=v['antenna_gain_dbi'],
                    receive_antenna_gain_dbi=v['antenna_gain_dbi'],
                    transmit_system_loss_db=v['system_loss_db'],
                    receive_system_loss_db=v['system_loss_db'],
                    receiver_sensitivity_dbm=v['receiver_sensitivity_dbm'])
    config = configuration or {}
    candidate = config.get('candidate')
    existing = config.get('existing_repeaters', {}).get(key)
    result = screen_radio_path(first, second, first_height, second_height,
        radio_frequency_mhz=config.get('frequency_mhz'),
        transmitter_radio_profile=profile(candidate), receiver_radio_profile=profile(existing),
        required_link_margin_db=0, fresnel_clearance_fraction=0.6,
        network_assumptions_available=True, budget=budget, deadline=deadline,
        terrain_evaluator=lambda **kwargs: analysis)
    rf = dict(propagation_model='crc_p1812', screening_state=result['state'],
              required_link_margin_db=result['required_link_margin_db'],
              basic_transmission_loss_db=result.get('basic_transmission_loss_db'),
              minimum_bidirectional_margin_db=result['minimum_link_margin_db'],
              status='unassessed', reason='; '.join(result['unassessed_reasons'] + result['unknown_reasons']),
              radio_parameters={'candidate': (candidate or {}).get('values', {}),
                                'existing_repeater': (existing or {}).get('values', {})})
    if result['state'] in ('pass', 'fail') and result.get('basic_transmission_loss_db') is not None and result['minimum_link_margin_db'] is not None:
        rf['status'] = 'calculated'
        for target, source in [('candidate_to_repeater','transmitter_to_receiver'), ('repeater_to_candidate','receiver_to_transmitter')]:
            d = result['directional_results'][source]
            rf[target] = dict(link_margin_db=d['link_margin_db'], received_signal_power_dbm=d['predicted_received_power_dbm'], receiver_sensitivity_dbm=d['receiver_sensitivity_dbm'])
    return rf


def _rf_path_diagnostics(
    distance_m,
    repeater_public_key,
    configuration,
    terrain_los_status,
    fresnel_status,
    *,
    terrain_failure_reason=None,
    deadline=None,
):
    result = {
        "status": "unavailable",
        "reason": None,
        "distance_m": distance_m,
        "frequency_mhz": (
            configuration["frequency_mhz"] if configuration else None
        ),
        "terrain_los_status": terrain_los_status,
        "fresnel_status": fresnel_status,
        "terrain_failure_reason": terrain_failure_reason,
        "warning": RF_DIAGNOSTIC_WARNING,
    }
    if configuration is None:
        result["reason"] = "radio_configuration_missing"
        return result

    missing = []
    if configuration["frequency_mhz"] is None:
        missing.append("frequency_mhz")
    candidate_profile = configuration["candidate"]
    missing.extend(
        f"candidate.{field}"
        for field in candidate_profile["missing_parameters"]
    )
    repeater_profile = configuration["existing_repeaters"].get(
        repeater_public_key
    )
    if repeater_profile is None:
        missing.append("existing_repeater.radio_profile")
    else:
        missing.extend(
            f"existing_repeater.{field}"
            for field in repeater_profile["missing_parameters"]
        )
    if missing:
        result.update(
            reason="radio_parameters_missing",
            missing_parameters=missing,
        )
        return result

    if terrain_los_status == "unassessed":
        result.update(
            status="unassessed",
            reason=terrain_failure_reason or "terrain_assessment_unassessed",
        )
        return result
    if terrain_los_status == "terrain_unavailable":
        result["reason"] = terrain_failure_reason or "terrain_unavailable"
        return result
    if deadline is not None and time.monotonic() >= deadline:
        result.update(status="unassessed", reason="planner_deadline_exhausted")
        return result
    if distance_m <= 0:
        result["reason"] = "zero_distance_unsupported"
        return result

    candidate = candidate_profile["values"]
    repeater = repeater_profile["values"]
    candidate_to_repeater = RadioPathParameters(
        transmit_power_dbm=candidate["transmit_power_dbm"],
        transmit_antenna_gain_dbi=candidate["antenna_gain_dbi"],
        receive_antenna_gain_dbi=repeater["antenna_gain_dbi"],
        transmit_system_loss_db=candidate["system_loss_db"],
        receive_system_loss_db=repeater["system_loss_db"],
        receiver_sensitivity_dbm=repeater["receiver_sensitivity_dbm"],
    )
    repeater_to_candidate = RadioPathParameters(
        transmit_power_dbm=repeater["transmit_power_dbm"],
        transmit_antenna_gain_dbi=repeater["antenna_gain_dbi"],
        receive_antenna_gain_dbi=candidate["antenna_gain_dbi"],
        transmit_system_loss_db=repeater["system_loss_db"],
        receive_system_loss_db=candidate["system_loss_db"],
        receiver_sensitivity_dbm=candidate["receiver_sensitivity_dbm"],
    )
    bidirectional = calculate_bidirectional_link_budget(
        distance_m,
        configuration["frequency_mhz"] * 1_000_000,
        candidate_to_repeater,
        repeater_to_candidate,
    )
    result.update(
        status="calculated",
        reason=None,
        free_space_path_loss_db=bidirectional.a_to_b.free_space_path_loss_db,
        candidate_to_repeater={
            "received_signal_power_dbm": bidirectional.a_to_b.received_signal_power_dbm,
            "receiver_sensitivity_dbm": bidirectional.a_to_b.receiver_sensitivity_dbm,
            "link_margin_db": bidirectional.a_to_b.link_margin_db,
        },
        repeater_to_candidate={
            "received_signal_power_dbm": bidirectional.b_to_a.received_signal_power_dbm,
            "receiver_sensitivity_dbm": bidirectional.b_to_a.receiver_sensitivity_dbm,
            "link_margin_db": bidirectional.b_to_a.link_margin_db,
        },
        minimum_bidirectional_margin_db=bidirectional.minimum_link_margin_db,
        radio_parameters={
            "candidate": dict(candidate),
            "existing_repeater": dict(repeater),
        },
        interpretation=(
            "Free-space baseline only. A calculated positive margin does not establish "
            "a viable or confirmed communication link."
        ),
    )
    return result


def _summarize_rf_diagnostics(
    path_diagnostics, configuration, *, unassessed_path_count=0
):
    counts = {
        "calculated": 0,
        "unavailable": 0,
        "unassessed": unassessed_path_count,
    }
    for path in path_diagnostics:
        counts[path["status"]] += 1
    if counts["calculated"] and (counts["unavailable"] or counts["unassessed"]):
        status = "partial"
    elif counts["calculated"]:
        status = "calculated"
    elif counts["unassessed"]:
        status = "unassessed"
    else:
        status = "unavailable"
    return {
        "status": status,
        "reason": (
            "no_assessed_candidate_to_repeater_paths"
            if not path_diagnostics and not unassessed_path_count
            else None
        ),
        "path_counts": counts,
        "configuration": _rf_configuration_summary(configuration),
        "warning": RF_DIAGNOSTIC_WARNING,
    }


def validate_connection_request(document):
    if not isinstance(document, dict):
        raise ValueError("Expected JSON object")
    allowed = {
        "candidate",
        "area",
        "candidate_height_m",
        "existing_height_m",
        "max_radius_km",
        "radio_frequency_mhz",
        "fresnel_clearance_fraction",
        "rf_configuration",
    }
    required = allowed - {
        "radio_frequency_mhz",
        "fresnel_clearance_fraction",
        "rf_configuration",
    }
    if not required.issubset(document) or set(document) - allowed:
        raise ValueError("Request must contain candidate, area, antenna heights, and max_radius_km")
    plan_document = {
        "area": document["area"],
        "candidate_height_m": document["candidate_height_m"],
        "existing_height_m": document["existing_height_m"],
        "max_radius_km": document["max_radius_km"],
    }
    for key in ("radio_frequency_mhz", "fresnel_clearance_fraction"):
        if key in document:
            plan_document[key] = document[key]
    if "rf_configuration" in document:
        plan_document["rf_configuration"] = document["rf_configuration"]
    plan = validate_plan_request(plan_document)
    candidate = document["candidate"]
    if not isinstance(candidate, dict) or set(candidate) != {"lat", "lon"}:
        raise ValueError("candidate must contain lat and lon")
    lat, lon = _finite_number(candidate.get("lat")), _finite_number(candidate.get("lon"))
    if (
        isinstance(candidate.get("lat"), bool)
        or isinstance(candidate.get("lon"), bool)
        or lat is None
        or lon is None
        or not (-90 <= lat <= 90 and -180 <= lon <= 180)
    ):
        raise ValueError("Candidate coordinates must be valid finite latitude and longitude values")
    if not _inside_area(lat, lon, plan["area"]):
        raise ValueError("Candidate coordinates must lie within the planning area")
    return {
        "candidate": {"lat": lat, "lon": lon},
        "area": plan["area"],
        "candidate_height_m": plan["candidate_height_m"],
        "existing_height_m": plan["existing_height_m"],
        "max_radius_km": plan["max_radius_km"],
        "radio_frequency_mhz": plan["radio_frequency_mhz"],
        "radio_frequency_source": plan["radio_frequency_source"],
        "fresnel_clearance_fraction": plan["fresnel_clearance_fraction"],
        "fresnel_clearance_fraction_source": plan["fresnel_clearance_fraction_source"],
        "rf_configuration": plan["rf_configuration"],
    }


def assess_candidate_connections(candidate, directory, request, dem_dir=None):
    """Assess bounded terrain visibility from one selected candidate to nearby repeaters."""
    nearby = []
    for repeater in directory:
        lat = _finite_number(repeater.get("lat"))
        lon = _finite_number(repeater.get("lon"))
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        distance = distance_km(candidate["lat"], candidate["lon"], lat, lon)
        if distance <= request["max_radius_km"]:
            nearby.append({
                "name": str(repeater.get("name") or "Unnamed repeater")[:160],
                "lat": lat,
                "lon": lon,
                "distance_km": distance,
                "_public_key": repeater.get("public_key"),
                "_existing_height_m": repeater.get("_existing_height_m", request["existing_height_m"]),
            })
    nearby.sort(key=lambda item: (item["distance_km"], item["name"].casefold(), item["lat"], item["lon"]))
    assessed_items = nearby[:MAX_CONNECTION_ASSESSMENTS]

    datasets, _, _ = _open_dem(dem_dir)
    deadline = time.monotonic() + CONNECTION_TIME_LIMIT_SECONDS
    work_budget = _TerrainWorkBudget()
    connections = []
    try:
        for index, repeater in enumerate(assessed_items):
            connection = {
                key: value for key, value in repeater.items()
                if not key.startswith("_")
            }
            connection["connection_id"] = index
            if not datasets:
                analysis = {
                    **_unassessed_los_analysis(work_budget),
                    "fresnel_status": "terrain_unavailable",
                    "terrain_failure_reason": "dem_missing",
                }
                connection.update(
                    status="terrain_unavailable",
                    detail="No usable local DEM is available.",
                )
            elif time.monotonic() >= deadline:
                work_budget.mark_unassessed("deadline_exhausted")
                analysis = _unassessed_los_analysis(work_budget)
                connection.update(
                    status="unassessed",
                    detail="The per-candidate terrain calculation time budget was reached.",
                )
            else:
                analysis = _los_analysis(
                    datasets,
                    (candidate["lat"], candidate["lon"]),
                    (repeater["lat"], repeater["lon"]),
                    request["candidate_height_m"],
                    repeater["_existing_height_m"],
                    radio_frequency_mhz=request["radio_frequency_mhz"],
                    fresnel_clearance_fraction=request["fresnel_clearance_fraction"],
                    budget=work_budget,
                    deadline=deadline,
                )
                visible = analysis["geometric_los"]
                if visible is True:
                    connection.update(
                        status="terrain_clear",
                        detail="No obstruction was found in the sampled terrain profile.",
                    )
                elif visible is False:
                    connection.update(
                        status="terrain_blocked",
                        detail="The sampled terrain profile obstructs the modelled path.",
                    )
                elif work_budget.last_failure_status == "unassessed":
                    if work_budget.last_failure_reason == "deadline_exhausted":
                        detail = "The per-candidate terrain calculation time budget was reached."
                    elif work_budget.last_failure_reason == "sample_limit_exhausted":
                        detail = f"The path exceeded the {MAX_LOS_SAMPLES_PER_PATH}-sample limit."
                    else:
                        detail = "The DEM-resolution terrain sample budget was reached."
                    connection.update(
                        status="unassessed",
                        detail=detail,
                    )
                else:
                    connection.update(
                        status="terrain_unavailable",
                        detail="Required DEM elevation is missing at an endpoint or along the path.",
                    )
            visible = analysis["geometric_los"]
            import os
            if os.environ.get('RF_PROPAGATION_MODEL') == 'crc_p1812':
                connection['rf_diagnostics'] = _crc_connection_diagnostics(
                    (candidate['lat'], candidate['lon']), (repeater['lat'], repeater['lon']),
                    request['candidate_height_m'], repeater['_existing_height_m'],
                    repeater['_public_key'], request['rf_configuration'], analysis, work_budget, deadline)
            else:
                connection["rf_diagnostics"] = _rf_path_diagnostics(
                    repeater["distance_km"] * 1000,
                    repeater["_public_key"],
                    request["rf_configuration"],
                    _terrain_los_status(
                        visible, analysis["terrain_failure_reason"]
                    ),
                    analysis["fresnel_status"],
                    terrain_failure_reason=analysis["terrain_failure_reason"],
                    deadline=deadline,
                )
            connection.update(
                fresnel_status=analysis["fresnel_status"],
                minimum_fresnel_clearance_m=analysis["minimum_fresnel_clearance_m"],
                minimum_fresnel_clearance_ratio=analysis["minimum_fresnel_clearance_ratio"],
            )
            connections.append(connection)
    finally:
        for dataset in datasets:
            dataset.close()

    counts = {
        "terrain_clear": 0,
        "terrain_blocked": 0,
        "unassessed": max(0, len(nearby) - len(assessed_items)),
        "terrain_unavailable": 0,
    }
    fresnel_counts = _new_fresnel_path_counts()
    fresnel_counts["unassessed"] = max(0, len(nearby) - len(assessed_items))
    for connection in connections:
        counts[connection["status"]] += 1
        fresnel_counts[connection["fresnel_status"]] += 1
    return {
        "candidate": candidate,
        "antenna_heights_m": {
            "candidate": request["candidate_height_m"],
            "existing_repeater": request["existing_height_m"],
        },
        "max_radius_km": request["max_radius_km"],
        "fresnel_assumptions": _fresnel_assumptions(request),
        "terrain_status": (
            "Terrain unavailable" if not datasets else
            "No nearby repeaters" if not nearby else
            "Terrain coverage partial"
            if counts["terrain_unavailable"] or counts["unassessed"] else
            "Terrain visibility assessed"
        ),
        "connections": connections,
        "connection_count": len(nearby),
        "assessment_count": len(assessed_items),
        "assessment_limit": MAX_CONNECTION_ASSESSMENTS,
        "omitted_connection_count": max(0, len(nearby) - len(assessed_items)),
        "counts": counts,
        "fresnel_path_counts": fresnel_counts,
        "rf_diagnostics": _summarize_rf_diagnostics(
            [connection["rf_diagnostics"] for connection in connections],
            request["rf_configuration"],
            unassessed_path_count=max(
                0, len(nearby) - len(assessed_items)
            ),
        ),
        "interpretation": (
            "Terrain visibility only; a clear path does not establish MeshCore radio connectivity."
        ),
    }


def _new_terrain_path_counts():
    return {
        "clear": 0,
        "blocked": 0,
        **{reason: 0 for reason in TERRAIN_PATH_FAILURE_REASONS},
    }


def _new_fresnel_path_counts():
    return {status: 0 for status in FRESNEL_PATH_STATUSES}


def _sum_fresnel_path_counts(candidates, key):
    totals = _new_fresnel_path_counts()
    for candidate in candidates:
        counts = candidate.get(key, {})
        for status in totals:
            totals[status] += counts.get(status, 0)
    return totals


def _record_fresnel_path_result(counts, analysis):
    status = analysis.get("fresnel_status")
    counts[status if status in counts else "unassessed"] += 1


def _sum_path_counts(candidates, key):
    totals = _new_terrain_path_counts()
    for candidate in candidates:
        counts = candidate.get(key, {})
        for name in totals:
            totals[name] += counts.get(name, 0)
    return totals


def _record_terrain_path_result(counts, visible, reason=None):
    if visible is True:
        counts["clear"] += 1
    elif visible is False:
        counts["blocked"] += 1
    else:
        failure = reason if reason in TERRAIN_PATH_FAILURE_REASONS else "elevation_unavailable"
        counts[failure] += 1


def _summarize_backhaul_paths(counts):
    clear = counts["clear"]
    blocked = counts["blocked"]
    incomplete = sum(counts[reason] for reason in TERRAIN_PATH_FAILURE_REASONS)
    total = clear + blocked + incomplete
    if clear:
        return "terrain_clear", True
    if incomplete:
        if counts["work_budget_exhausted"] or counts["sample_limit_exhausted"] or counts["deadline_exhausted"]:
            return "unassessed", None
        return "terrain_unavailable", None
    if blocked and blocked == total:
        return "terrain_blocked", False
    return "unassessed", None


def _append_incomplete_path_warnings(warnings, subject, counts):
    if counts["dem_missing"]:
        warnings.append(f"{subject}: no usable DEM was available.")
    if counts["dem_coverage_missing"]:
        warnings.append(f"{subject}: DEM coverage did not include one or more required path locations.")
    if counts["nodata"]:
        warnings.append(f"{subject}: one or more required DEM samples were nodata.")
    if counts["invalid_dem"] or counts["elevation_unavailable"]:
        warnings.append(f"{subject}: one or more DEM elevations could not be assessed.")
    if counts["work_budget_exhausted"]:
        warnings.append(f"{subject}: unassessed paths reached the shared terrain work budget.")
    if counts["sample_limit_exhausted"]:
        warnings.append(
            f"{subject}: unassessed paths exceeded the {MAX_LOS_SAMPLES_PER_PATH}-sample path limit."
        )
    if counts["deadline_exhausted"]:
        warnings.append(
            f"{subject}: unassessed paths reached the {PLANNING_TIME_LIMIT_SECONDS:g}-second planner deadline."
        )


def _assess_terrain(
    candidates, targets, repeaters, request, datasets, deadline, work_budget
):
    selected_targets = _sample_evenly(targets, MAX_TERRAIN_TARGETS)
    selected_candidates = sorted(candidates, key=lambda item: (-item["_base_rank"], item["lat"], item["lon"]))[
        :MAX_TERRAIN_CANDIDATES
    ]
    selected_ids = {id(candidate) for candidate in selected_candidates}
    assessed = []
    for candidate in candidates:
        if not work_budget.check_deadline(deadline):
            elevation = None
            failure_reason = "deadline_exhausted"
        elif not work_budget.charge(len(datasets)):
            elevation = None
            failure_reason = "work_budget_exhausted"
        else:
            elevation = _sample_candidate_elevation(
                datasets,
                candidate["lat"],
                candidate["lon"],
                work_budget,
                deadline,
            )
            if not work_budget.check_deadline(deadline):
                elevation = None
                failure_reason = "deadline_exhausted"
            else:
                failure_reason = None if elevation is not None else "elevation_unavailable"
        candidate["terrain_assessed"] = elevation is not None
        candidate["elevation_m"] = elevation
        candidate["_elevation_failure_reason"] = failure_reason

    for candidate in selected_candidates:
        candidate["_terrain_path_selected"] = True
        candidate_position = (candidate["lat"], candidate["lon"])
        visible_targets = []
        target_path_counts = _new_terrain_path_counts()
        fresnel_target_path_counts = _new_fresnel_path_counts()
        fresnel_target_paths = []
        eligible_targets = []
        for target in selected_targets:
            distance = distance_km(*candidate_position, target["lat"], target["lon"])
            if distance <= request["max_radius_km"]:
                eligible_targets.append((target, distance))
        eligible_target_weight = sum(target["weight"] for target, _ in eligible_targets)
        assessed_target_weight = 0.0
        visible_weight = 0.0
        for target, distance in eligible_targets:
            if not work_budget.check_deadline(deadline):
                work_budget.mark_unassessed("deadline_exhausted")
                analysis = _unassessed_los_analysis(work_budget)
            else:
                analysis = _los_analysis(
                    datasets,
                    candidate_position,
                    (target["lat"], target["lon"]),
                    request["candidate_height_m"],
                    2.0,
                    radio_frequency_mhz=request["radio_frequency_mhz"],
                    fresnel_clearance_fraction=request["fresnel_clearance_fraction"],
                    budget=work_budget,
                    deadline=deadline,
                )
            visible = analysis["geometric_los"]
            failure_reason = analysis["terrain_failure_reason"]
            _record_terrain_path_result(target_path_counts, visible, failure_reason)
            _record_fresnel_path_result(fresnel_target_path_counts, analysis)
            fresnel_target_paths.append({
                "lat": target["lat"],
                "lon": target["lon"],
                "category": target["category"],
                "distance_km": distance,
                "status": analysis["fresnel_status"],
                "minimum_fresnel_clearance_m": analysis["minimum_fresnel_clearance_m"],
                "minimum_fresnel_clearance_ratio": analysis["minimum_fresnel_clearance_ratio"],
            })
            if visible is None:
                continue
            assessed_target_weight += target["weight"]
            if visible:
                visible_weight += target["weight"]
                visible_targets.append({
                    "lat": target["lat"], "lon": target["lon"],
                    "category": target["category"], "distance_km": distance,
                })

        links = sorted(
            [
                (
                    distance_km(*candidate_position, repeater["lat"], repeater["lon"]),
                    repeater,
                )
                for repeater in repeaters
            ],
            key=lambda item: item[0],
        )
        eligible_links = [
            (distance, repeater)
            for distance, repeater in links
            if distance <= request["max_radius_km"]
        ]
        visible_links = []
        backhaul_path_counts = _new_terrain_path_counts()
        fresnel_backhaul_path_counts = _new_fresnel_path_counts()
        fresnel_backhaul_paths = []
        for distance, repeater in eligible_links:
            if not work_budget.check_deadline(deadline):
                work_budget.mark_unassessed("deadline_exhausted")
                analysis = _unassessed_los_analysis(work_budget)
            else:
                analysis = _los_analysis(
                    datasets,
                    candidate_position,
                    (repeater["lat"], repeater["lon"]),
                    request["candidate_height_m"],
                    request["existing_height_m"],
                    radio_frequency_mhz=request["radio_frequency_mhz"],
                    fresnel_clearance_fraction=request["fresnel_clearance_fraction"],
                    budget=work_budget,
                    deadline=deadline,
                )
            visible = analysis["geometric_los"]
            failure_reason = analysis["terrain_failure_reason"]
            _record_terrain_path_result(backhaul_path_counts, visible, failure_reason)
            _record_fresnel_path_result(fresnel_backhaul_path_counts, analysis)
            fresnel_backhaul_paths.append({
                "name": repeater["name"],
                "lat": repeater["lat"],
                "lon": repeater["lon"],
                "distance_km": distance,
                "status": analysis["fresnel_status"],
                "fresnel_status": analysis["fresnel_status"],
                "terrain_los_status": _terrain_los_status(
                    visible, failure_reason
                ),
                "terrain_failure_reason": failure_reason,
                "minimum_fresnel_clearance_m": analysis["minimum_fresnel_clearance_m"],
                "minimum_fresnel_clearance_ratio": analysis["minimum_fresnel_clearance_ratio"],
                "_repeater_public_key": repeater.get("public_key"),
            })
            if visible:
                visible_links.append({
                    "name": repeater["name"],
                    "lat": repeater["lat"],
                    "lon": repeater["lon"],
                    "distance_km": distance,
                })

        backhaul_status, backhaul_visible = _summarize_backhaul_paths(backhaul_path_counts)
        candidate["terrain_assessed"] = candidate["elevation_m"] is not None
        candidate["terrain_visibility_targets"] = visible_targets[:20]
        candidate["terrain_visible_existing_repeaters"] = visible_links[:10]
        candidate["fresnel_target_path_counts"] = fresnel_target_path_counts
        candidate["fresnel_target_paths"] = fresnel_target_paths
        candidate["fresnel_backhaul_path_counts"] = fresnel_backhaul_path_counts
        candidate["fresnel_backhaul_paths"] = fresnel_backhaul_paths
        candidate["terrain_unassessed_target_count"] = sum(
            target_path_counts[reason] for reason in TERRAIN_PATH_FAILURE_REASONS
        )
        candidate["terrain_target_path_counts"] = target_path_counts
        candidate["terrain_visibility_assessed_weight_fraction"] = (
            assessed_target_weight / eligible_target_weight
            if eligible_target_weight else None
        )
        candidate["backhaul_terrain_path_counts"] = backhaul_path_counts
        candidate["backhaul_terrain_status"] = backhaul_status
        candidate["backhaul_terrain_assessed"] = backhaul_status in (
            "terrain_clear",
            "terrain_blocked",
        )
        candidate["backhaul_terrain_visible"] = backhaul_visible
        candidate["score_breakdown"]["terrain_visibility"] = (
            100 * visible_weight / eligible_target_weight
            if eligible_target_weight and assessed_target_weight else None
        )
        candidate["score_breakdown"]["relative_candidate_elevation"] = None
        candidate["_visible_target_weight"] = visible_weight
        candidate["_visible_target_total"] = eligible_target_weight
        candidate["_link_visible"] = backhaul_visible
        candidate["_link_status"] = backhaul_status
        if candidate["elevation_m"] is not None:
            assessed.append(candidate)

    if assessed:
        elevations = [candidate["elevation_m"] for candidate in assessed]
        low, high = min(elevations), max(elevations)
        for candidate in assessed:
            candidate["score_breakdown"]["relative_candidate_elevation"] = (
                50.0 if high == low else 100 * (candidate["elevation_m"] - low) / (high - low)
            )
            if candidate["_link_status"] == "terrain_blocked":
                candidate["score_breakdown"]["geographic_backhaul_potential"] = 0.0
            breakdown = candidate["score_breakdown"]
            available = [
                (name, weight) for name, weight in request["score_weights"].items()
                if breakdown[name] is not None
            ]
            candidate["score"] = sum(breakdown[name] * weight for name, weight in available) / sum(weight for _, weight in available)
    for candidate in candidates:
        if id(candidate) not in selected_ids:
            candidate["warnings"].append(
                f"Terrain line-of-sight checks were limited to the top {MAX_TERRAIN_CANDIDATES} candidates; "
                "this candidate retains its geographic-only score."
            )
        elif not candidate["terrain_assessed"]:
            reason = candidate.get("_elevation_failure_reason")
            if reason == "deadline_exhausted":
                candidate["warnings"].append("Candidate elevation was unassessed because the planner deadline was reached.")
            elif reason == "work_budget_exhausted":
                candidate["warnings"].append("Candidate elevation was unassessed because the shared terrain work budget was exhausted.")
            else:
                candidate["warnings"].append("Candidate elevation is unavailable from the configured DEM.")
        if id(candidate) in selected_ids:
            _append_incomplete_path_warnings(
                candidate["warnings"], "Survey-target terrain assessment", candidate["terrain_target_path_counts"]
            )
            _append_incomplete_path_warnings(
                candidate["warnings"], "Backhaul terrain assessment", candidate["backhaul_terrain_path_counts"]
            )
        if candidate["geographic_backhaul_available"] and candidate.get("backhaul_terrain_status") == "terrain_blocked":
            candidate["warnings"].append("All assessed backhaul paths are terrain-blocked.")
        elif candidate["geographic_backhaul_available"] and candidate.get("backhaul_terrain_status") in ("unassessed", "terrain_unavailable"):
            candidate["warnings"].append("Geographic backhaul is distance-only; terrain connectivity remains unassessed.")
        elif not candidate["geographic_backhaul_available"]:
            candidate["warnings"].append("No known repeater is within the selected geographic backhaul radius.")
    return candidates


def _prepare_connectivity_snapshot(
    rows,
    directory,
    connectivity_rows,
    scan_capped,
    available_observation_count,
):
    source_rows = connectivity_rows
    if source_rows is None:
        source_rows = rows
    if isinstance(available_observation_count, bool) or not isinstance(
        available_observation_count, int
    ) or available_observation_count < 0:
        available_observation_count = None
    try:
        staged_rows = list(islice(
            iter(source_rows),
            MAX_CONNECTIVITY_DIAGNOSTIC_OBSERVATIONS + 1,
        ))
    except TypeError:
        return {
            "status": "incomplete",
            "scan": {
                "available_packet_observation_count": available_observation_count,
                "available_count_known": (
                    available_observation_count is not None
                ),
                "limit": MAX_CONNECTIVITY_DIAGNOSTIC_OBSERVATIONS,
                "observations_scanned": 0,
                "capped": bool(scan_capped),
            },
            "warnings": [
                "The connectivity graph could not be completed because the "
                "observation batch is invalid."
            ],
            "failure_reason": "invalid_observation_batch",
            "evidence": None,
            "graph": None,
        }
    internally_capped = len(staged_rows) > MAX_CONNECTIVITY_DIAGNOSTIC_OBSERVATIONS
    staged_rows = staged_rows[:MAX_CONNECTIVITY_DIAGNOSTIC_OBSERVATIONS]
    packet_rows = [
        row for row in staged_rows
        if not isinstance(row, Mapping) or row.get("kind") == "packet"
    ]
    capped = bool(scan_capped or internally_capped)

    snapshot = {
        "status": (
            "partial" if capped
            else "no_packet_observations" if not packet_rows
            else "available"
        ),
        "scan": {
            "available_packet_observation_count": available_observation_count,
            "available_count_known": available_observation_count is not None,
            "limit": MAX_CONNECTIVITY_DIAGNOSTIC_OBSERVATIONS,
            "observations_scanned": len(packet_rows),
            "capped": capped,
        },
        "warnings": [],
        "evidence": None,
        "graph": None,
    }
    if capped:
        snapshot["warnings"].append(
            "Only the most recent "
            f"{MAX_CONNECTIVITY_DIAGNOSTIC_OBSERVATIONS} packet observations "
            "were scanned; connectivity evidence is partial."
        )
    if available_observation_count is None:
        snapshot["warnings"].append(
            "The complete database packet-observation count is unknown; "
            "completeness applies only to the supplied observation batch."
        )
    if not packet_rows:
        snapshot["warnings"].append(
            "No packet observations were available in the scanned batch."
        )
    if not directory:
        snapshot["warnings"].append(
            "The repeater directory is empty; routing hashes cannot be "
            "resolved to directory identities."
        )
    snapshot["warnings"].append(
        "Route-hash relationships are inferred evidence only; directory "
        "presence does not establish an active repeater or verified "
        "radio connectivity."
    )

    try:
        evidence = extract_connectivity_evidence(packet_rows, directory)
        graph = build_connectivity_graph(evidence)
    except (TypeError, ValueError):
        snapshot["status"] = "incomplete"
        snapshot["failure_reason"] = "analysis_limit_or_invalid_evidence"
        snapshot["warnings"].append(
            "The connectivity graph could not be completed because the "
            "evidence was invalid or an analysis limit was reached."
        )
        return snapshot

    snapshot["evidence"] = evidence
    snapshot["graph"] = graph
    return snapshot


def _connectivity_graph_diagnostics(snapshot, directory, public_keys):
    graph = snapshot["graph"]
    evidence = snapshot["evidence"]
    diagnostics = {
        "status": snapshot["status"],
        "evidence_type": "inferred_route_adjacency_not_verified_connectivity",
        "radio_connectivity_verified": False,
        "active_repeater_status_available": False,
        "independent_transmission_count_available": False,
        "scan": dict(snapshot["scan"]),
        "warnings": list(snapshot["warnings"]),
        "repeater_summaries": [],
    }
    if graph is None:
        diagnostics["graph"] = {
            "status": "incomplete",
            "failure_reason": snapshot["failure_reason"],
        }
        return diagnostics

    route_hash_occurrences = Counter()
    distinct_route_hashes = {status: set() for status in (
        "unique_match", "ambiguous", "unknown"
    )}
    for route in evidence["routes"]:
        for hop in route["hops"]:
            status = hop["identity_status"]
            route_hash_occurrences[status] += 1
            distinct_route_hashes[status].add(
                (hop["hash_width_bytes"], hop["hash"])
            )

    components = weakly_connected_components(graph)
    component_sizes = sorted(len(component["public_keys"]) for component in components)
    if component_sizes:
        middle = len(component_sizes) // 2
        median_component_size = (
            component_sizes[middle]
            if len(component_sizes) % 2
            else (
                component_sizes[middle - 1] + component_sizes[middle]
            ) / 2
        )
        component_size_summary = {
            "minimum": component_sizes[0],
            "median": median_component_size,
            "maximum": component_sizes[-1],
        }
    else:
        component_size_summary = {"minimum": 0, "median": 0, "maximum": 0}

    edge_support_observation_count = sum(
        edge["evidence_observation_count"]
        for edge in graph["directed_edges"]
    )
    session_evidence = evidence_counts_by_session(graph)
    known_sessions = {
        item["session_id"]
        for item in session_evidence
        if item["session_id"] is not None
    }
    unresolved_reasons = Counter(
        item["reason"] for item in graph["unresolved_adjacencies"]
    )
    extraction = evidence["diagnostics"]
    processed = extraction["observations_scanned"]
    valid_decoded_route_count = max(
        0,
        processed
        - extraction["invalid_observation_count"]
        - extraction["malformed_route_count"],
    )
    graph_summary = {
        "status": "partial" if snapshot["scan"]["capped"] else "complete_for_scan",
        "valid_decoded_route_count": valid_decoded_route_count,
        "invalid_decoded_route_count": (
            extraction["invalid_observation_count"]
            + extraction["malformed_route_count"]
        ),
        "supported_flood_route_observation_count": (
            extraction["supported_route_observation_count"]
            + extraction["duplicate_observation_count"]
        ),
        "duplicate_observation_count": extraction["duplicate_observation_count"],
        "unsupported_route_type_count": extraction["unsupported_route_type_count"],
        "deduplicated_route_hash_occurrence_counts": {
            status: route_hash_occurrences[status]
            for status in ("unique_match", "ambiguous", "unknown")
        },
        "distinct_route_hash_counts": {
            status: len(distinct_route_hashes[status])
            for status in ("unique_match", "ambiguous", "unknown")
        },
        "inferred_graph_node_count": len(graph["nodes"]),
        "repeaters_in_inferred_edges": len(nodes_with_inferred_connections(graph)),
        "directed_inferred_edge_count": len(graph["directed_edges"]),
        "inferred_component_count": len(components),
        "inferred_component_size_summary": component_size_summary,
        "unresolved_hop_count": len(graph["unresolved_hops"]),
        "unresolved_adjacency_count": len(graph["unresolved_adjacencies"]),
        "unresolved_adjacencies_by_reason": dict(sorted(unresolved_reasons.items())),
        "edge_support_observation_count": edge_support_observation_count,
        "distinct_edge_support_session_count": len(known_sessions),
        "directory_entry_count": len(directory),
    }
    diagnostics["graph"] = graph_summary

    try:
        repeater_summaries = summarize_repeater_connectivity(graph, public_keys)
    except (TypeError, ValueError):
        diagnostics["status"] = "incomplete"
        diagnostics["graph"]["status"] = "summary_incomplete"
        diagnostics["warnings"].append(
            "Per-repeater connectivity summaries could not be completed "
            "within the configured limits."
        )
        return diagnostics

    if snapshot["scan"]["capped"]:
        for summary in repeater_summaries:
            if summary["route_hash_evidence_status"] == (
                "not_seen_in_scanned_route_evidence"
            ):
                summary["route_hash_evidence_status"] = "not_seen_in_capped_scan"
                summary["directory_only"] = None
    diagnostics["repeater_summaries"] = repeater_summaries
    return diagnostics


def plan_repeater_sites(
    rows,
    directory,
    request,
    dem_dir=None,
    connectivity_rows=None,
    connectivity_scan_capped=False,
    connectivity_observation_count=None,
):
    """Return bounded candidate areas with evidence-aware, explainable scores."""
    if len(rows) > MAX_PLANNING_ROWS:
        raise PlanningLimitError(f"Planning evidence scan is limited to {MAX_PLANNING_ROWS} rows")
    area = request["area"]
    evidence = collect_planning_evidence(rows, directory, area)
    connectivity_snapshot = None
    if request.get("include_connectivity", False):
        connectivity_snapshot = _prepare_connectivity_snapshot(
            rows,
            directory,
            connectivity_rows,
            connectivity_scan_capped,
            connectivity_observation_count,
        )
    candidates = _candidate_grid(request)
    if len(candidates) > MAX_GRID_SIZE * MAX_GRID_SIZE:
        raise PlanningLimitError("Candidate grid exceeds the configured maximum")
    targets = evidence["targets"]
    strong_receptions = [
        point for point in evidence["receptions"]
        if not point["weak"] and point["rssi"] >= -100
    ]
    repeaters = _valid_directory_positions(directory, area, request["max_radius_km"])
    deadline = time.monotonic() + PLANNING_TIME_LIMIT_SECONDS
    terrain_work_budget = _TerrainWorkBudget()
    candidate_scores = []
    for candidate in candidates:
        if time.monotonic() > deadline:
            raise PlanningLimitError("Planning exceeded its 12-second calculation budget")
        candidate_scores.append(_base_candidate_score(
            candidate,
            targets,
            strong_receptions,
            repeaters,
            request,
            evidence["survey"]["evidence_quality_score"],
        ))
    datasets, terrain_status, terrain_warning = _open_dem(dem_dir)
    terrain_used = False
    terrain_computation_limited = False
    terrain_coverage = {
        "candidate_sites_assessed": 0,
        "candidate_paths_checked": 0,
        "candidate_path_limit": MAX_TERRAIN_CANDIDATES,
        "candidate_sites_without_elevation": 0,
        "target_paths_unavailable": 0,
        "candidate_elevation_failure_counts": {
            reason: 0 for reason in TERRAIN_PATH_FAILURE_REASONS
        },
        "target_path_counts": _new_terrain_path_counts(),
        "backhaul_path_counts": _new_terrain_path_counts(),
        "fresnel_target_path_counts": _new_fresnel_path_counts(),
        "fresnel_backhaul_path_counts": _new_fresnel_path_counts(),
    }
    if datasets:
        try:
            terrain_candidates = _assess_terrain(
                candidate_scores,
                targets,
                repeaters,
                request,
                datasets,
                deadline,
                terrain_work_budget,
            )
        finally:
            for dataset in datasets:
                dataset.close()
        terrain_coverage["candidate_sites_assessed"] = sum(
            candidate["terrain_assessed"] for candidate in terrain_candidates
        )
        terrain_coverage["candidate_paths_checked"] = sum(
            candidate.get("_terrain_path_selected", False) for candidate in terrain_candidates
        )
        terrain_coverage["candidate_sites_without_elevation"] = sum(
            not candidate["terrain_assessed"] for candidate in terrain_candidates
        )
        for candidate in terrain_candidates:
            elevation_failure = candidate.get("_elevation_failure_reason")
            if elevation_failure in TERRAIN_PATH_FAILURE_REASONS:
                terrain_coverage["candidate_elevation_failure_counts"][elevation_failure] += 1
        terrain_coverage["target_path_counts"] = _sum_path_counts(
            terrain_candidates, "terrain_target_path_counts"
        )
        terrain_coverage["backhaul_path_counts"] = _sum_path_counts(
            terrain_candidates, "backhaul_terrain_path_counts"
        )
        terrain_coverage["fresnel_target_path_counts"] = _sum_fresnel_path_counts(
            terrain_candidates, "fresnel_target_path_counts"
        )
        terrain_coverage["fresnel_backhaul_path_counts"] = _sum_fresnel_path_counts(
            terrain_candidates, "fresnel_backhaul_path_counts"
        )
        terrain_coverage["target_paths_unavailable"] = sum(
            terrain_coverage["target_path_counts"][reason]
            for reason in TERRAIN_PATH_FAILURE_REASONS
        )
        terrain_coverage["backhaul_paths_unavailable"] = sum(
            terrain_coverage["backhaul_path_counts"][reason]
            for reason in TERRAIN_PATH_FAILURE_REASONS
        )
        terrain_used = terrain_coverage["candidate_sites_assessed"] > 0
        candidate_scores = terrain_candidates
        candidate_elevation_failures = terrain_coverage["candidate_elevation_failure_counts"]
        target_path_counts = terrain_coverage["target_path_counts"]
        backhaul_path_counts = terrain_coverage["backhaul_path_counts"]
        terrain_computation_limited = any(
            counts[reason] > 0
            for counts in (
                candidate_elevation_failures,
                target_path_counts,
                backhaul_path_counts,
            )
            for reason in (
                "work_budget_exhausted",
                "sample_limit_exhausted",
                "deadline_exhausted",
            )
        )
        partial_reasons = []
        if terrain_used or terrain_computation_limited:
            if len(candidates) > MAX_TERRAIN_CANDIDATES:
                partial_reasons.append(
                    f"line-of-sight checks were capped at {MAX_TERRAIN_CANDIDATES} candidate sites"
                )
            if len(targets) > MAX_TERRAIN_TARGETS:
                partial_reasons.append(
                    f"terrain visibility checks sampled {MAX_TERRAIN_TARGETS} of {len(targets)} survey targets"
                )
            if candidate_elevation_failures["elevation_unavailable"]:
                partial_reasons.append(
                    f"{candidate_elevation_failures['elevation_unavailable']} candidate elevations are missing or invalid"
                )
            for reason, label in (
                ("dem_missing", "DEM unavailable"),
                ("dem_coverage_missing", "DEM coverage missing"),
                ("nodata", "DEM nodata samples"),
                ("invalid_dem", "invalid DEM data"),
                ("elevation_unavailable", "missing or invalid elevations"),
                ("work_budget_exhausted", "shared terrain work budget exhausted"),
                ("sample_limit_exhausted", "per-path sample limit reached"),
                ("deadline_exhausted", "planner deadline reached"),
            ):
                count = candidate_elevation_failures[reason]
                if count:
                    partial_reasons.append(f"{count} candidate elevations: {label}")
                count = target_path_counts[reason]
                if count:
                    partial_reasons.append(f"{count} target paths: {label}")
                count = backhaul_path_counts[reason]
                if count:
                    partial_reasons.append(f"{count} backhaul paths: {label}")
            if terrain_coverage["target_paths_unavailable"]:
                partial_reasons.append(
                    f"{terrain_coverage['target_paths_unavailable']} target paths were not fully assessed"
                )
            if partial_reasons:
                terrain_status = "Terrain analysis partial"
                terrain_warning = "Incomplete terrain assessment: " + "; ".join(partial_reasons) + "."
        else:
            terrain_status = "Terrain unavailable"
            terrain_warning = "No candidate elevation could be obtained from the configured DEM; using geographic analysis only."
            datasets = []
            candidate_scores = [
                _base_candidate_score(
                    candidate,
                    targets,
                    strong_receptions,
                    repeaters,
                    request,
                    evidence["survey"]["evidence_quality_score"],
                )
                for candidate in _candidate_grid(request)
            ]
    ranked = sorted(candidate_scores, key=lambda item: (-item["score"], item["lat"], item["lon"]))
    # Experimental comparison only: does not change production selection or scores.
    # Uses geographical target proximity, not terrain/RF coverage predictions.
    from whole_area_experiment import compare_site_diversity
    grid_distance_for_comparison = max(
        request["area_width_km"] / (request["grid_size"] - 1),
        request["area_height_km"] / (request["grid_size"] - 1),
    )
    whole_area_comparison = compare_site_diversity(
        ranked, targets, count=request["recommendation_count"],
        radius_km=request["max_radius_km"],
        min_separation_km=max(0.5, grid_distance_for_comparison * 0.7),
    )

    if not terrain_used:
        for candidate in ranked:
            if terrain_computation_limited:
                candidate["warnings"].append(
                    "Terrain assessment was incomplete; geographic-only values do not establish coverage."
                )
            else:
                candidate["warnings"].append("Geographic-only planning; DEM terrain visibility is unavailable.")
            if candidate["geographic_backhaul_available"]:
                candidate["warnings"].append("Backhaul is based on distance only, not a verified terrain path.")
            else:
                candidate["warnings"].append("No known repeater is within the selected geographic backhaul radius.")

    grid_distance = max(
        request["area_width_km"] / (request["grid_size"] - 1),
        request["area_height_km"] / (request["grid_size"] - 1),
    )
    min_separation_km = max(0.5, grid_distance * 0.7)
    selected = []
    for candidate in ranked:
        if any(
            distance_km(candidate["lat"], candidate["lon"], chosen["lat"], chosen["lon"]) < min_separation_km
            for chosen in selected
        ):
            continue
        candidate["rank"] = len(selected) + 1
        candidate["site_inspection_required"] = True
        candidate["warnings"].append(
            "Candidate area only: access, permissions, power, mounting, interference, and physical suitability are unknown."
        )
        if not targets:
            candidate["warnings"].append("No weak/uncertain surveyed targets were identified in this planning area.")
        if evidence["survey"]["evidence_quality_score"] < 20:
            candidate["warnings"].append("Survey evidence is sparse; ranking is especially uncertain.")
        visibility_score = candidate["score_breakdown"]["terrain_visibility"]
        if candidate["terrain_assessed"] and visibility_score == 0:
            candidate["warnings"].append("No sampled weak/uncertain survey target had terrain line of sight from this candidate.")
        elif candidate["terrain_assessed"] and targets and visibility_score is None:
            candidate["warnings"].append("Terrain coverage was insufficient to assess visibility to surveyed targets.")
        selected.append(candidate)
        if len(selected) >= request["recommendation_count"]:
            break

    connectivity_diagnostics = None
    if connectivity_snapshot is not None:
        selected_public_keys = sorted({
            public_key
            for candidate in selected
            for public_key in candidate.get("_backhaul_repeater_public_keys", [])
        })
        summary_public_keys = selected_public_keys[
            :MAX_GRAPH_DIAGNOSTIC_REPEATER_KEYS
        ]
        connectivity_diagnostics = _connectivity_graph_diagnostics(
            connectivity_snapshot,
            directory,
            summary_public_keys,
        )
        omitted_summary_count = len(selected_public_keys) - len(summary_public_keys)
        if omitted_summary_count:
            connectivity_diagnostics["repeater_summaries_omitted"] = (
                omitted_summary_count
            )
            connectivity_diagnostics["warnings"].append(
                "Some candidate backhaul repeaters were omitted from the "
                "bounded per-repeater summary."
            )
        summary_by_key = {
            summary["public_key"]: summary
            for summary in connectivity_diagnostics["repeater_summaries"]
        }
        for candidate in selected:
            candidate_keys = candidate.get(
                "_backhaul_repeater_public_keys", []
            )
            candidate_summaries = [
                summary_by_key[key]
                for key in candidate_keys
                if key in summary_by_key
            ]
            candidate["connectivity_diagnostics"] = {
                "status": connectivity_diagnostics["status"],
                "considered_backhaul_repeater_public_keys": candidate_keys,
                "backhaul_repeater_count": len(candidate_keys),
                "directory_only_repeater_count": (
                    sum(summary["directory_only"] is True
                        for summary in candidate_summaries)
                    if (
                        len(candidate_summaries) == len(candidate_keys)
                        and all(
                            summary["directory_only"] is not None
                            for summary in candidate_summaries
                        )
                    )
                    else None
                ),
                "repeaters_with_inferred_relationship_count": (
                    sum(
                        summary["connectivity_status"]
                        == "inferred_relationships_present"
                        for summary in candidate_summaries
                    )
                    if len(candidate_summaries) == len(candidate_keys)
                    else None
                ),
                "radio_connectivity_verified": False,
            }
            for path in candidate["fresnel_backhaul_paths"]:
                public_key = path.get("_repeater_public_key")
                if (
                    isinstance(public_key, str)
                    and public_key.lower() in summary_by_key
                ):
                    path["connectivity_repeater_public_key"] = (
                        public_key.lower()
                    )

    for candidate in selected:
        rf_path_diagnostics = []
        for path in candidate["fresnel_backhaul_paths"]:
            repeater_public_key = path.pop("_repeater_public_key", None)
            path["rf_diagnostics"] = _rf_path_diagnostics(
                path["distance_km"] * 1000,
                repeater_public_key,
                request["rf_configuration"],
                path["terrain_los_status"],
                path["fresnel_status"],
                terrain_failure_reason=path["terrain_failure_reason"],
                deadline=deadline,
            )
            rf_path_diagnostics.append(path["rf_diagnostics"])
        candidate["rf_diagnostics"] = _summarize_rf_diagnostics(
            rf_path_diagnostics,
            request["rf_configuration"],
        )
        for key in list(candidate):
            if key.startswith("_"):
                del candidate[key]

    return {
        "planning_mode": "PASSIVE REPEATER PLACEMENT PLANNER",
        "planning_area": area,
        "area_dimensions_km": {
            "width": request["area_width_km"],
            "height": request["area_height_km"],
            "area": request["area_km2"],
        },
        "settings": {
            "candidate_height_m": request["candidate_height_m"],
            "existing_repeater_height_m": request["existing_height_m"],
            "max_radius_km": request["max_radius_km"],
            "recommendation_count": request["recommendation_count"],
            "grid_size": request["grid_size"],
            "radio_frequency_mhz": request["radio_frequency_mhz"],
            "fresnel_clearance_fraction": request["fresnel_clearance_fraction"],
            "candidate_count_evaluated": len(candidates),
            "candidate_count_terrain_assessed": terrain_coverage["candidate_sites_assessed"],
        },
        "terrain_status": (
            terrain_status
            if terrain_used or terrain_computation_limited
            else "Terrain unavailable"
        ),
        "terrain_warning": terrain_warning,
        "terrain_coverage": terrain_coverage,
        "score_note": (
            "Composite score is an explainable relative planning priority, not a probability, "
            "radio coverage prediction, or guarantee of connectivity."
        ),
        "scoring_weights": dict(request["score_weights"]),
        "fresnel_assumptions": _fresnel_assumptions(request),
        "rf_diagnostics": _summarize_rf_diagnostics(
            [
                path["rf_diagnostics"]
                for candidate in selected
                for path in candidate["fresnel_backhaul_paths"]
            ],
            request["rf_configuration"],
        ),
        "evidence_thresholds": {
            "weak_rssi_dbm_or_lower": WEAK_RSSI_DBM,
            "weak_rssi_used_only_without_snr": True,
            "weak_snr_db_or_lower": WEAK_SNR_DB,
            "survey_cell_size_m": SURVEY_CELL_SIZE_M,
            "uncertain_cell": "GPS survey samples without a recorded packet in the same 500 m cell",
        },
        "coverage_footprint_status": (
            "No validated radio coverage footprint is produced. Terrain-visible target links are geographic line-of-sight only and do not establish radio connectivity."
            if terrain_used else
            "Terrain analysis was incomplete. Terrain paths are unassessed and do not establish radio coverage."
            if terrain_computation_limited else
            "No coverage footprint or terrain visibility is available. Results are preliminary geographic analysis only."
        ),
        "evidence_note": evidence["evidence_note"],
        "observed_repeaters": summarize_observed_repeaters(rows, directory, area),
        "survey": evidence["survey"],
        "evidence_diagnostics": evidence["diagnostics"],
        "receptions": evidence["receptions"],
        "tracks": evidence["tracks"],
        "uncertain_survey_targets": [
            {"lat": target["lat"], "lon": target["lon"], "category": target["category"]}
            for target in targets if target["category"] == "uncertain_survey"
        ][:MAX_MAP_POINTS],
        "weak_reception_targets": [
            {"lat": target["lat"], "lon": target["lon"], "category": target["category"]}
            for target in targets if target["category"] == "weak"
        ][:MAX_MAP_POINTS],
        "existing_repeaters": [
            {key: value for key, value in repeater.items() if key != "public_key"}
            for repeater in repeaters
        ][:MAX_MAP_POINTS],
        "candidates": selected,
        "whole_area_comparison": whole_area_comparison,
        **(
            {"connectivity_diagnostics": connectivity_diagnostics}
            if connectivity_diagnostics is not None
            else {}
        ),
    }


def _bullington_profile(fractions, elevations, distance_m, first_height,
                        second_height, frequency_mhz, clearance_fraction, radius):
    """Basic Bullington construction on curvature-adjusted terrain, P.526.

    Distances in metres; Bullington empirical correction uses kilometres.
    Not the complete delta-Bullington or P.1812 model.
    """
    ht, hr = elevations[0]+first_height, elevations[-1]+second_height
    d = distance_m
    wavelength = 299792458.0/(frequency_mhz*1e6)
    points = [(f*d, h+d*d*f*(1-f)/(2*radius))
              for f,h in zip(fractions[1:-1], elevations[1:-1]) if 0 < f < 1]
    if not points:
        return dict(geometric_los=None, fresnel_status="unassessed",
                    minimum_fresnel_clearance_m=None, minimum_fresnel_clearance_ratio=None,
                    terrain_failure_reason="diffraction_profile_unavailable")
    slope = (hr-ht)/d
    st = max((h-ht)/x for x,h in points)
    clearances = [(ht+slope*x-h, math.sqrt(wavelength*x*(d-x)/d)) for x,h in points]
    ratio = min(c/r for c,r in clearances)
    clearance = min(c for c,r in clearances)
    if st < slope:
        nu = -math.sqrt(2)*ratio
    else:
        sr = max((h-hr)/(d-x) for x,h in points)
        denom = st+sr
        if denom <= 0:
            nu = -math.sqrt(2)*ratio
        else:
            x = (hr-ht+sr*d)/denom
            if not 0 < x < d:
                nu = -math.sqrt(2)*ratio
            else:
                nu = (ht+st*x-(ht+slope*x))*math.sqrt(2*d/(wavelength*x*(d-x)))
    j = 0.0 if nu <= -0.78 else 6.9+20*math.log10(math.sqrt((nu-0.1)**2+1)+nu-0.1)
    loss = j+(1-math.exp(-j/6))*(10+0.02*d/1000)
    return dict(geometric_los=clearance>=0,
                fresnel_status=("geometric_los_blocked" if clearance<0 else
                    "sufficient_fresnel_clearance" if ratio>=clearance_fraction else "insufficient_fresnel_clearance"),
                minimum_fresnel_clearance_m=clearance, minimum_fresnel_clearance_ratio=ratio,
                terrain_failure_reason=None, diffraction_loss_db=loss)
