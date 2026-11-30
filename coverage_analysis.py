"""Reusable passive coverage-analysis helpers.

Routing hashes are probabilistic path evidence, not authenticated transmitter
identity. Reception quality is reported independently from route identity.
"""

import math
import re
from collections.abc import Iterable, Mapping
from statistics import median

from coverage import build_index, decode_route

EARTH_RADIUS_M = 6_371_008.8
RSSI_MIN_DBM = -200.0
RSSI_MAX_DBM = 20.0
MAX_REPEATERS = 100_000
MAX_OBSERVATIONS = 100_000
MIN_CELL_SIZE_M = 1.0
MAX_CELL_SIZE_M = 1_000_000.0

MATCH_UNIQUE = "unique_match"
MATCH_AMBIGUOUS = "ambiguous"
MATCH_UNKNOWN = "unknown"

_PUBLIC_KEY_PATTERN = re.compile(r"[a-fA-F0-9]{64}\Z")


def _finite_number(value):
    if isinstance(value, bool):
        return None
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


def _normalized_repeaters(repeaters):
    if isinstance(repeaters, (str, bytes, Mapping)) or not isinstance(repeaters, Iterable):
        raise TypeError("repeaters must be an iterable of repeater mappings")

    by_key = {}
    for index, repeater in enumerate(repeaters):
        if index >= MAX_REPEATERS:
            raise ValueError(f"repeaters exceeds the {MAX_REPEATERS} item limit")
        if not isinstance(repeater, Mapping):
            continue
        public_key = repeater.get("public_key")
        if not isinstance(public_key, str) or not _PUBLIC_KEY_PATTERN.fullmatch(public_key):
            continue
        key = public_key.lower()
        if key not in by_key:
            by_key[key] = repeater

    normalized = [
        {"public_key": key}
        for key in sorted(by_key)
    ]
    return normalized, by_key


def _classify_hash(hash_value, width, prefix_index):
    matched = sorted(set(prefix_index.get((width, hash_value), ())))
    if len(matched) == 1:
        status = MATCH_UNIQUE
    elif matched:
        status = MATCH_AMBIGUOUS
    else:
        status = MATCH_UNKNOWN
    return {"status": status, "candidate_repeater_keys": matched}


def extract_route_candidates(payload_hex, repeaters):
    """Decode route hashes and retain all matching repeater identities per hop.

    The route's final hop is summarized separately; preceding hops are returned
    as intermediate candidates. Only route types handled by the existing
    coverage classifier (0 and 1) are matched.
    """
    normalized, _ = _normalized_repeaters(repeaters)
    route = decode_route(payload_hex)
    if (
        not route
        or route["route_type"] not in (0, 1)
        or not route["hops"]
    ):
        return {
            "route_type": route["route_type"] if route else None,
            "hash_width": route["width"] if route else None,
            "identity": {
                "status": MATCH_UNKNOWN,
                "final_candidate": None,
                "intermediate_candidates": [],
            },
        }

    prefix_index = build_index(normalized)
    width = route["width"]
    hop_candidates = []
    for hop_index, hash_value in enumerate(route["hops"]):
        match = _classify_hash(hash_value, width, prefix_index)
        hop_candidates.append({
            "hop_index": hop_index,
            "hash": hash_value,
            **match,
        })

    final_candidate = hop_candidates[-1]
    return {
        "route_type": route["route_type"],
        "hash_width": width,
        "identity": {
            "status": final_candidate["status"],
            "final_candidate": final_candidate,
            "intermediate_candidates": hop_candidates[:-1],
        },
    }


def geographical_distance_m(lat1, lon1, lat2, lon2):
    """Return great-circle distance in metres, or None for invalid coordinates."""
    lat1, lon1 = _finite_number(lat1), _finite_number(lon1)
    lat2, lon2 = _finite_number(lat2), _finite_number(lon2)
    if not all(_valid_position(lat, lon) for lat, lon in ((lat1, lon1), (lat2, lon2))):
        return None

    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = phi2 - phi1
    delta_lambda = math.radians(lon2 - lon1)
    haversine = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    )
    central_angle = 2 * math.asin(min(1.0, math.sqrt(max(0.0, haversine))))
    return EARTH_RADIUS_M * central_angle


def distance_to_candidate_repeaters(reception, candidate_repeater_keys, repeaters):
    """Measure distance to each supplied candidate without selecting a nearest one."""
    if not isinstance(reception, Mapping):
        raise TypeError("reception must be a mapping")
    if isinstance(candidate_repeater_keys, (str, bytes)) or not isinstance(
        candidate_repeater_keys, Iterable
    ):
        raise TypeError("candidate_repeater_keys must be an iterable of public keys")

    _, repeater_by_key = _normalized_repeaters(repeaters)
    lat = _finite_number(reception.get("lat"))
    lon = _finite_number(reception.get("lon"))
    candidates = set()
    for index, key in enumerate(candidate_repeater_keys):
        if index >= MAX_REPEATERS:
            raise ValueError(
                f"candidate_repeater_keys exceeds the {MAX_REPEATERS} item limit"
            )
        if isinstance(key, str) and _PUBLIC_KEY_PATTERN.fullmatch(key):
            candidates.add(key.lower())

    distances = []
    for key in sorted(candidates):
        repeater = repeater_by_key.get(key)
        distance = None
        if repeater is not None:
            distance = geographical_distance_m(
                lat, lon, repeater.get("lat"), repeater.get("lon")
            )
        distances.append({"public_key": key, "distance_m": distance})
    return distances


def calculate_snr_margin(snr_db, required_snr_db):
    """Return observed SNR minus the caller-supplied required threshold.

    SNR is accepted when finite; no radio-mode threshold is inferred. An invalid
    observation returns None, while an invalid required threshold is an error.
    """
    required = _finite_number(required_snr_db)
    if required is None:
        raise ValueError("required_snr_db must be a finite number")
    observed = _finite_number(snr_db)
    if observed is None:
        return None
    return observed - required


def _safe_token(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return None


def _observation_signature(row, lat, lon, rssi, snr):
    session = row.get("session_id")
    if not isinstance(session, str) or not session:
        session = None
    payload = row.get("payload_hex")
    if isinstance(payload, str):
        payload = payload.lower()
    else:
        payload = None
    return (
        session,
        _safe_token(row.get("ts")),
        lat,
        lon,
        rssi,
        snr,
        payload,
        _safe_token(row.get("node_id")),
    )


def _cell_coordinates(lat, lon, cell_size_m):
    lat_step = math.degrees(cell_size_m / EARTH_RADIUS_M)
    lat_index = math.floor((lat + 90.0) / lat_step)
    south = -90.0 + lat_index * lat_step
    north = min(90.0, south + lat_step)
    center_lat = (south + north) / 2.0

    longitude_scale = abs(math.cos(math.radians(center_lat)))
    if longitude_scale < 1e-12:
        longitude_step = 360.0
    else:
        longitude_step = math.degrees(
            cell_size_m / (EARTH_RADIUS_M * longitude_scale)
        )

    normalized_lon = -180.0 if lon == 180.0 else lon
    if longitude_step >= 360.0:
        lon_index = 0
        center_lon = 0.0
    else:
        lon_index = math.floor((normalized_lon + 180.0) / longitude_step)
        west = -180.0 + lon_index * longitude_step
        east = min(180.0, west + longitude_step)
        center_lon = (west + east) / 2.0
    return (lat_index, lon_index), center_lat, center_lon


def aggregate_receptions(observations, *, cell_size_m=100.0, required_snr_db=None):
    """Aggregate valid reception quality into deterministic geographic cells.

    Coordinates use latitude bands with longitude cell widths adjusted for
    latitude. RSSI uses the broad validity bounds shared with location analysis;
    SNR is included when finite. Duplicate measurement records are counted once.
    """
    cell_size = _finite_number(cell_size_m)
    if cell_size is None or not MIN_CELL_SIZE_M <= cell_size <= MAX_CELL_SIZE_M:
        raise ValueError(
            f"cell_size_m must be between {MIN_CELL_SIZE_M:g} and "
            f"{MAX_CELL_SIZE_M:g} metres"
        )
    required = None
    if required_snr_db is not None:
        required = _finite_number(required_snr_db)
        if required is None:
            raise ValueError("required_snr_db must be a finite number")
    if isinstance(observations, (str, bytes, Mapping)) or not isinstance(
        observations, Iterable
    ):
        raise TypeError("observations must be an iterable of observation mappings")

    diagnostics = {
        "invalid_observation": 0,
        "non_packet": 0,
        "invalid_coordinates": 0,
        "invalid_rssi": 0,
        "invalid_snr": 0,
        "duplicates": 0,
    }
    cells = {}
    seen = set()
    for index, row in enumerate(observations):
        if index >= MAX_OBSERVATIONS:
            raise ValueError(f"observations exceeds the {MAX_OBSERVATIONS} item limit")
        if not isinstance(row, Mapping):
            diagnostics["invalid_observation"] += 1
            continue
        if "kind" in row and row.get("kind") != "packet":
            diagnostics["non_packet"] += 1
            continue

        lat = _finite_number(row.get("lat"))
        lon = _finite_number(row.get("lon"))
        if not _valid_position(lat, lon):
            diagnostics["invalid_coordinates"] += 1
            continue
        rssi = _finite_number(row.get("rssi"))
        if rssi is None or not RSSI_MIN_DBM <= rssi <= RSSI_MAX_DBM:
            diagnostics["invalid_rssi"] += 1
            continue
        raw_snr = row.get("snr")
        snr = _finite_number(raw_snr)
        if raw_snr is not None and snr is None:
            diagnostics["invalid_snr"] += 1

        signature = _observation_signature(row, lat, lon, rssi, snr)
        if signature in seen:
            diagnostics["duplicates"] += 1
            continue
        seen.add(signature)

        cell_id, center_lat, center_lon = _cell_coordinates(lat, lon, cell_size)
        cell = cells.setdefault(cell_id, {
            "center": {"lat": center_lat, "lon": center_lon},
            "rssi": [],
            "snr": [],
            "snr_margin": [],
            "sessions": set(),
            "observation_count": 0,
        })
        cell["rssi"].append(rssi)
        cell["observation_count"] += 1
        session = row.get("session_id")
        if isinstance(session, str) and session:
            cell["sessions"].add(session)
        if snr is not None:
            cell["snr"].append(snr)
            if required is not None:
                cell["snr_margin"].append(calculate_snr_margin(snr, required))

    result_cells = []
    for cell_id in sorted(cells):
        cell = cells[cell_id]
        quality = {
            "median_rssi_dbm": median(cell["rssi"]),
            "median_snr_db": median(cell["snr"]) if cell["snr"] else None,
            "observation_count": cell["observation_count"],
            "snr_observation_count": len(cell["snr"]),
            "session_count": len(cell["sessions"]),
        }
        if required is not None:
            quality["required_snr_db"] = required
            quality["median_snr_margin_db"] = (
                median(cell["snr_margin"]) if cell["snr_margin"] else None
            )
        result_cells.append({
            "cell_id": list(cell_id),
            "center": cell["center"],
            "quality": quality,
        })

    return {
        "cell_size_m": cell_size,
        "cells": result_cells,
        "diagnostics": diagnostics,
    }
