"""Reusable passive coverage-analysis helpers.

Routing hashes are probabilistic path evidence, not authenticated transmitter
identity. Reception quality is reported independently from route identity.
"""

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from types import MappingProxyType

from coverage import build_index, decode_route

EARTH_RADIUS_M = 6_371_008.8
RSSI_MIN_DBM = -200.0
RSSI_MAX_DBM = 20.0
MAX_REPEATERS = 100_000
MAX_OBSERVATIONS = 100_000
MAX_PERCENTILE_VALUES = 100_000
MAX_CANDIDATE_DISTANCE_RESULTS = 100_000
MAX_ANALYSIS_HOPS = 250_000
MIN_CELL_SIZE_M = 1.0
MAX_CELL_SIZE_M = 1_000_000.0
INDEPENDENT_COUNT_UNAVAILABLE = (
    "The observation schema has no packet-level transmission identifier; "
    "database rows cannot establish independent RF transmissions."
)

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


class PreparedRepeaterIndex:
    """Reusable, deterministic index for 1-, 2- and 3-byte route hashes."""

    __slots__ = ("_prefix_index", "_repeaters_by_key", "_public_keys")

    def __init__(self, repeaters):
        normalized, source_by_key = _normalized_repeaters(repeaters)
        built = build_index(normalized)
        self._prefix_index = MappingProxyType({
            index_key: tuple(sorted(set(keys)))
            for index_key, keys in built.items()
        })
        self._repeaters_by_key = MappingProxyType({
            key: MappingProxyType({
                "public_key": key,
                "name": str(source.get("name") or ""),
                "lat": source.get("lat"),
                "lon": source.get("lon"),
            })
            for key, source in sorted(source_by_key.items())
        })
        self._public_keys = tuple(sorted(source_by_key))

    @property
    def public_keys(self):
        return self._public_keys

    def candidate_keys(self, width, hash_value):
        return self._prefix_index.get((width, hash_value), ())

    def get_repeater(self, public_key):
        return self._repeaters_by_key.get(public_key)


def prepare_repeater_index(repeaters):
    """Prepare a directory once and reuse it across packet analyses."""
    if isinstance(repeaters, PreparedRepeaterIndex):
        return repeaters
    return PreparedRepeaterIndex(repeaters)


def _match_status(candidate_keys):
    if len(candidate_keys) == 1:
        return MATCH_UNIQUE
    if candidate_keys:
        return MATCH_AMBIGUOUS
    return MATCH_UNKNOWN


def _decode_route_candidates(payload_hex, prepared_index):
    route = decode_route(payload_hex)
    if (
        not route
        or route["route_type"] not in (0, 1)
        or not route["hops"]
    ):
        return route, []

    width = route["width"]
    hops = []
    for hop_index, hash_value in enumerate(route["hops"]):
        candidates = prepared_index.candidate_keys(width, hash_value)
        hops.append({
            "hop_index": hop_index,
            "hash": hash_value,
            "width": width,
            "status": _match_status(candidates),
            "candidate_repeater_keys": candidates,
        })
    return route, hops


def extract_route_candidates(payload_hex, repeaters):
    """Decode route hashes and retain all matching repeater identities per hop.

    The route's final hop is summarized separately; preceding hops are returned
    as intermediate candidates. Only route types handled by the existing
    coverage classifier (0 and 1) are matched. ``repeaters`` may be either a
    directory iterable (backward compatible) or a prepared index reused across
    packets.
    """
    prepared_index = prepare_repeater_index(repeaters)
    route, hop_candidates = _decode_route_candidates(payload_hex, prepared_index)
    if not hop_candidates:
        return {
            "route_type": route["route_type"] if route else None,
            "hash_width": route["width"] if route else None,
            "identity": {
                "status": MATCH_UNKNOWN,
                "final_candidate": None,
                "intermediate_candidates": [],
            },
        }
    if sum(len(hop["candidate_repeater_keys"]) for hop in hop_candidates) > (
        MAX_CANDIDATE_DISTANCE_RESULTS
    ):
        raise ValueError(
            "route candidate identities exceed the "
            f"{MAX_CANDIDATE_DISTANCE_RESULTS} result limit"
        )

    serializable_hops = [
        {
            "hop_index": hop["hop_index"],
            "hash": hop["hash"],
            "status": hop["status"],
            "candidate_repeater_keys": list(hop["candidate_repeater_keys"]),
        }
        for hop in hop_candidates
    ]

    final_candidate = serializable_hops[-1]
    return {
        "route_type": route["route_type"],
        "hash_width": route["width"],
        "identity": {
            "status": final_candidate["status"],
            "final_candidate": final_candidate,
            "intermediate_candidates": serializable_hops[:-1],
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

    prepared_index = prepare_repeater_index(repeaters)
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
        repeater = prepared_index.get_repeater(key)
        distance = None
        if repeater is not None:
            distance = geographical_distance_m(
                lat, lon, repeater.get("lat"), repeater.get("lon")
            )
        distances.append({"public_key": key, "distance_m": distance})
    return distances


def analyze_reception_route(payload_hex, reception, repeaters):
    """Return all route candidates with their per-reception geographic distances."""
    prepared_index = prepare_repeater_index(repeaters)
    route_analysis = extract_route_candidates(payload_hex, prepared_index)
    identity = route_analysis["identity"]
    candidate_hops = []
    if identity["final_candidate"] is not None:
        candidate_hops.append(identity["final_candidate"])
    candidate_hops.extend(identity["intermediate_candidates"])
    distance_result_count = sum(
        len(hop["candidate_repeater_keys"]) for hop in candidate_hops
    )
    if distance_result_count > MAX_CANDIDATE_DISTANCE_RESULTS:
        raise ValueError(
            "route candidate distances exceed the "
            f"{MAX_CANDIDATE_DISTANCE_RESULTS} result limit"
        )

    def add_distances(hop):
        return {
            **hop,
            "candidate_distances": distance_to_candidate_repeaters(
                reception,
                hop["candidate_repeater_keys"],
                prepared_index,
            ),
        }

    updated_identity = {
        "status": identity["status"],
        "final_candidate": (
            add_distances(identity["final_candidate"])
            if identity["final_candidate"] is not None
            else None
        ),
        "intermediate_candidates": [
            add_distances(hop) for hop in identity["intermediate_candidates"]
        ],
    }
    return {
        "route_type": route_analysis["route_type"],
        "hash_width": route_analysis["hash_width"],
        "identity": updated_identity,
    }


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
    margin = observed - required
    return margin if math.isfinite(margin) else None


def calculate_percentile(values, percentile):
    """Return a linear-interpolated percentile (the common type-7 definition)."""
    quantile = _finite_number(percentile)
    if quantile is None or not 0 <= quantile <= 100:
        raise ValueError("percentile must be between 0 and 100")
    if isinstance(values, (str, bytes, Mapping)) or not isinstance(values, Iterable):
        raise TypeError("values must be an iterable of numbers")
    numbers = []
    for index, value in enumerate(values):
        if index >= MAX_PERCENTILE_VALUES:
            raise ValueError(
                f"values exceeds the {MAX_PERCENTILE_VALUES} item limit"
            )
        number = _finite_number(value)
        if number is not None:
            numbers.append(number)
    ordered = sorted(numbers)
    if not ordered:
        return None
    position = (len(ordered) - 1) * quantile / 100.0
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return (
        ordered[lower] * (1.0 - fraction)
        + ordered[upper] * fraction
    )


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
    band_count = math.ceil(180.0 / lat_step)
    lat_index = min(math.floor((lat + 90.0) / lat_step), band_count - 1)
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
        west, east = -180.0, 180.0
        center_lon = 0.0
    else:
        lon_index = math.floor((normalized_lon + 180.0) / longitude_step)
        west = -180.0 + lon_index * longitude_step
        east = min(180.0, west + longitude_step)
        center_lon = (west + east) / 2.0
    area_m2 = (
        EARTH_RADIUS_M ** 2
        * math.radians(east - west)
        * (
            math.sin(math.radians(north))
            - math.sin(math.radians(south))
        )
    )
    return (lat_index, lon_index), center_lat, center_lon, area_m2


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

        cell_id, center_lat, center_lon, area_m2 = _cell_coordinates(
            lat, lon, cell_size
        )
        cell = cells.setdefault(cell_id, {
            "center": {"lat": center_lat, "lon": center_lon},
            "area_m2": area_m2,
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
                margin = calculate_snr_margin(snr, required)
                if margin is not None:
                    cell["snr_margin"].append(margin)

    result_cells = []
    for cell_id in sorted(cells):
        cell = cells[cell_id]
        session_count = len(cell["sessions"])
        area_km2 = cell["area_m2"] / 1_000_000.0
        quality = {
            "median_rssi_dbm": calculate_percentile(cell["rssi"], 50),
            "median_snr_db": calculate_percentile(cell["snr"], 50),
            "snr_10th_percentile_db": calculate_percentile(cell["snr"], 10),
            "observation_count": cell["observation_count"],
            "snr_observation_count": len(cell["snr"]),
            "session_count": session_count,
            "independent_reception_count": None,
            "independent_reception_count_available": False,
            "independent_reception_count_reason": INDEPENDENT_COUNT_UNAVAILABLE,
            "cell_area_km2": area_km2,
            "reception_density_per_km2": (
                cell["observation_count"] / area_km2 if area_km2 > 0 else None
            ),
        }
        if required is not None:
            quality["required_snr_db"] = required
            quality["median_snr_margin_db"] = (
                calculate_percentile(cell["snr_margin"], 50)
            )
        result_cells.append({
            "cell_id": list(cell_id),
            "center": cell["center"],
            "survey_confidence": {
                "distinct_session_count": session_count,
                "session_support": (
                    "multiple_sessions" if session_count > 1
                    else "single_session" if session_count == 1
                    else "session_ids_unavailable"
                ),
                "independent_reception_count_available": False,
            },
            "quality": quality,
        })

    return {
        "cell_size_m": cell_size,
        "cells": result_cells,
        "diagnostics": diagnostics,
    }


def analyze_coverage(
    observations,
    repeaters,
    *,
    cell_size_m=100.0,
    required_snr_db=None,
    repeater_key=None,
):
    """Analyze passive receptions for reusable map and planner evidence.

    Candidate identities are stored once per distinct route hash in
    ``routing_hashes``; packet records refer to those entries by width and hash.
    ``repeater_key`` filters only the packet and attribution evidence. Geographic
    measurement cells remain route-agnostic and never imply repeater coverage.
    """
    prepared_index = prepare_repeater_index(repeaters)
    if repeater_key is not None and (
        not isinstance(repeater_key, str)
        or not _PUBLIC_KEY_PATTERN.fullmatch(repeater_key)
        or prepared_index.get_repeater(repeater_key.lower()) is None
    ):
        raise ValueError("repeater_key must identify a repeater in the prepared index")
    if isinstance(observations, (str, bytes, Mapping)) or not isinstance(
        observations, Iterable
    ):
        raise TypeError("observations must be an iterable of observation mappings")

    diagnostics = {
        "invalid_observation": 0,
        "non_packet": 0,
        "duplicates": 0,
        "invalid_coordinates": 0,
        "invalid_rssi": 0,
        "invalid_snr": 0,
        "invalid_route_payload": 0,
        "unknown_route": 0,
    }
    seen = set()
    quality_rows = []
    records = []
    hash_catalog = {}
    hash_usage = Counter()
    route_status_counts = Counter()
    sessions = set()
    distance_result_count = 0
    analysis_hop_count = 0

    def compact_hop(hop, lat, lon):
        nonlocal distance_result_count
        candidates = hop["candidate_repeater_keys"]
        candidate_distances = None
        if _valid_position(lat, lon):
            distance_result_count += len(candidates)
            if distance_result_count > MAX_CANDIDATE_DISTANCE_RESULTS:
                raise ValueError(
                    "analysis candidate distances exceed the "
                    f"{MAX_CANDIDATE_DISTANCE_RESULTS} result limit"
                )
            candidate_distances = distance_to_candidate_repeaters(
                {"lat": lat, "lon": lon},
                candidates,
                prepared_index,
            )
        return {
            "hop_index": hop["hop_index"],
            "width": hop["width"],
            "hash": hop["hash"],
            "status": hop["status"],
            "candidate_count": len(candidates),
            "candidate_distances": candidate_distances,
        }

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
        rssi = _finite_number(row.get("rssi"))
        raw_snr = row.get("snr")
        snr = _finite_number(raw_snr)
        if not _valid_position(lat, lon):
            diagnostics["invalid_coordinates"] += 1
        if rssi is None or not RSSI_MIN_DBM <= rssi <= RSSI_MAX_DBM:
            diagnostics["invalid_rssi"] += 1
        if raw_snr is not None and snr is None:
            diagnostics["invalid_snr"] += 1

        signature = _observation_signature(row, lat, lon, rssi, snr)
        if signature in seen:
            diagnostics["duplicates"] += 1
            continue
        seen.add(signature)

        session = row.get("session_id")
        if (
            isinstance(session, str)
            and session
            and _valid_position(lat, lon)
            and rssi is not None
            and RSSI_MIN_DBM <= rssi <= RSSI_MAX_DBM
        ):
            sessions.add(session)
        quality_rows.append({
            "kind": "packet",
            "session_id": session,
            "ts": _safe_token(row.get("ts")),
            "lat": lat,
            "lon": lon,
            "rssi": rssi,
            "snr": snr,
            "payload_hex": row.get("payload_hex"),
            "node_id": _safe_token(row.get("node_id")),
        })

        route, hop_matches = _decode_route_candidates(
            row.get("payload_hex"), prepared_index
        )
        analysis_hop_count += len(hop_matches)
        if analysis_hop_count > MAX_ANALYSIS_HOPS:
            raise ValueError(
                f"analysis exceeds the {MAX_ANALYSIS_HOPS} route-hop limit"
            )
        if route is None:
            diagnostics["invalid_route_payload"] += 1
        if not hop_matches:
            diagnostics["unknown_route"] += 1
            route_status_counts[MATCH_UNKNOWN] += 1
            route_evidence = {
                "route_type": route["route_type"] if route else None,
                "hash_width": route["width"] if route else None,
                "identity_status": MATCH_UNKNOWN,
                "final_hop": None,
                "intermediate_hops": [],
            }
        else:
            intermediate = hop_matches[:-1]
            final = hop_matches[-1]
            used_hashes = set()
            for stage, stage_hops in (
                ("intermediate", intermediate),
                ("final", (final,)),
            ):
                for hop in stage_hops:
                    hash_key = (hop["width"], hop["hash"])
                    if not hop["candidate_repeater_keys"]:
                        continue
                    hash_catalog[hash_key] = hop
                    usage_key = (stage, hop["width"], hop["hash"])
                    if usage_key not in used_hashes:
                        hash_usage[usage_key] += 1
                        used_hashes.add(usage_key)

            route_status_counts[final["status"]] += 1
            if final["status"] == MATCH_UNKNOWN:
                diagnostics["unknown_route"] += 1

        public_key = repeater_key.lower() if repeater_key else None
        final_hop = hop_matches[-1] if hop_matches else None
        selected_final = bool(
            public_key
            and final_hop
            and public_key in final_hop["candidate_repeater_keys"]
        )
        selected_intermediate = [
            hop for hop in hop_matches[:-1]
            if public_key and public_key in hop["candidate_repeater_keys"]
        ]
        if public_key and not (selected_final or selected_intermediate):
            continue

        if hop_matches:
            route_evidence = {
                "route_type": route["route_type"],
                "hash_width": route["width"],
                "identity_status": final_hop["status"],
                "final_hop": compact_hop(final_hop, lat, lon),
                "intermediate_hops": [
                    compact_hop(hop, lat, lon)
                    for hop in hop_matches[:-1]
                ],
            }
        reception = {
            "id": _safe_token(row.get("id")),
            "session": session if isinstance(session, str) else None,
            "ts": _safe_token(row.get("ts")),
            "lat": lat,
            "lon": lon,
            "rssi": (
                rssi if rssi is not None and RSSI_MIN_DBM <= rssi <= RSSI_MAX_DBM
                else None
            ),
            "snr": snr,
            "routing": route_evidence,
        }
        if public_key:
            repeater = prepared_index.get_repeater(public_key)
            distance = geographical_distance_m(
                lat, lon, repeater.get("lat"), repeater.get("lon")
            )
            reception["selected_repeater_evidence"] = {
                "public_key": public_key,
                "final_hop_compatible": selected_final,
                "final_hop_distance_m": distance if selected_final else None,
                "intermediate_hops": [
                    {"hop_index": hop["hop_index"], "distance_m": distance}
                    for hop in selected_intermediate
                ],
            }
        records.append(reception)

    aggregate = aggregate_receptions(
        quality_rows,
        cell_size_m=cell_size_m,
        required_snr_db=required_snr_db,
    )

    attribution = {}
    for (stage, width, hash_value), occurrence_count in sorted(hash_usage.items()):
        evidence = hash_catalog[(width, hash_value)]
        status = evidence["status"]
        for key in evidence["candidate_repeater_keys"]:
            entry = attribution.setdefault(key, {
                "public_key": key,
                "name": prepared_index.get_repeater(key).get("name", ""),
                "identity_assurance": "probabilistic_route_evidence",
                "final_hop": {
                    "candidate_observation_count": 0,
                    "unique_match_observation_count": 0,
                    "ambiguous_candidate_observation_count": 0,
                    "by_hash": {},
                },
                "intermediate_hop": {
                    "candidate_observation_count": 0,
                    "unique_match_observation_count": 0,
                    "ambiguous_candidate_observation_count": 0,
                    "by_hash": {},
                },
            })
            summary = entry[f"{stage}_hop"]
            if status == MATCH_UNIQUE:
                unique_count = occurrence_count
                ambiguous_count = 0
            else:
                unique_count = 0
                ambiguous_count = occurrence_count
            summary["candidate_observation_count"] += occurrence_count
            summary["unique_match_observation_count"] += unique_count
            summary["ambiguous_candidate_observation_count"] += ambiguous_count
            summary["by_hash"][f"{width}:{hash_value}"] = {
                "width": width,
                "hash": hash_value,
                "candidate_observation_count": occurrence_count,
                "unique_match_observation_count": unique_count,
                "ambiguous_candidate_observation_count": ambiguous_count,
            }

    attribution_rows = []
    for key in sorted(attribution):
        if repeater_key and key != repeater_key.lower():
            continue
        row = attribution[key]
        for stage in ("final_hop", "intermediate_hop"):
            row[stage]["by_hash"] = [
                row[stage]["by_hash"][hash_key]
                for hash_key in sorted(row[stage]["by_hash"])
            ]
        attribution_rows.append(row)

    routing_hashes = [
        {
            "width": width,
            "hash": hash_value,
            "status": hop["status"],
            "candidate_repeater_keys": list(hop["candidate_repeater_keys"]),
        }
        for (width, hash_value), hop in sorted(hash_catalog.items())
    ]
    session_count = len(sessions)
    accepted_count = sum(
        cell["quality"]["observation_count"] for cell in aggregate["cells"]
    )
    warnings = []
    for diagnostic, label in (
        ("invalid_coordinates", "Some packet observations have invalid GPS coordinates."),
        ("invalid_rssi", "Some packet observations have missing or invalid RSSI."),
        ("invalid_snr", "Some supplied SNR measurements are invalid and were omitted."),
        ("duplicates", "Exact duplicate observation records were counted once."),
        ("invalid_route_payload", "Some packet route payloads could not be decoded."),
        ("unknown_route", "Some packets have no classifiable final-hop route hash."),
    ):
        if diagnostics[diagnostic]:
            warnings.append(label)
    if accepted_count == 0:
        warnings.append("No observations had both valid coordinates and RSSI for cell aggregation.")
    if session_count < 2:
        warnings.append("Survey evidence comes from fewer than two identified sessions.")

    return {
        "cells": aggregate["cells"],
        "receptions": records,
        "routing_hashes": routing_hashes,
        "attribution": attribution_rows,
        "survey_confidence": {
            "status": "descriptive_only",
            "distinct_session_count": session_count,
            "session_support": (
                "multiple_sessions" if session_count > 1
                else "single_session" if session_count == 1
                else "session_ids_unavailable"
            ),
            "independent_reception_count": None,
            "independent_reception_count_available": False,
            "independent_reception_count_reason": INDEPENDENT_COUNT_UNAVAILABLE,
        },
        "data_quality": {
            "diagnostics": diagnostics,
            "aggregation_diagnostics": aggregate["diagnostics"],
            "warnings": warnings,
        },
        "summary": {
            "unique_observation_count": len(seen),
            "aggregated_observation_count": accepted_count,
            "final_hop_status_counts": {
                status: route_status_counts.get(status, 0)
                for status in (MATCH_UNIQUE, MATCH_AMBIGUOUS, MATCH_UNKNOWN)
            },
        },
        "cell_size_m": aggregate["cell_size_m"],
    }
