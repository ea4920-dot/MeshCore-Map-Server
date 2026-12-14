"""Extract bounded, inferred adjacency evidence from MeshCore flood paths.

Route hashes are short, probabilistic identifiers. The emitted adjacencies are
not verified radio links, and database observations cannot establish independent
transmissions without a packet-level identifier.
"""

from collections.abc import Iterable, Mapping
from hashlib import sha256
import math

from wardriving.protocol import decode_route
from wardriving.coverage_analysis import (
    MAX_ANALYSIS_HOPS,
    MAX_OBSERVATIONS,
    MAX_REPEATERS,
    prepare_repeater_index,
)

MAX_CONNECTIVITY_OBSERVATIONS = MAX_OBSERVATIONS
MAX_CONNECTIVITY_ROUTE_HOPS = MAX_ANALYSIS_HOPS
MAX_CONNECTIVITY_REPEATERS = MAX_REPEATERS
MAX_CONNECTIVITY_CANDIDATE_REFERENCES = 100_000
MAX_PROVENANCE_TOKEN_CHARS = 256

INDEPENDENT_TRANSMISSION_COUNT_REASON = (
    "The observation schema has no packet-level transmission identifier."
)
ADJACENCY_EVIDENCE_TYPE = "inferred_route_adjacency_not_verified_connectivity"


def _safe_token(value):
    if isinstance(value, str):
        return value[:MAX_PROVENANCE_TOKEN_CHARS]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return None


def _stable_token_key(value):
    if isinstance(value, bool):
        return (0, int(value))
    if isinstance(value, (int, float)):
        return (0, value)
    if isinstance(value, str):
        return (1, value)
    return (2, "")


def _provenance_sort_key(provenance):
    return (
        _stable_token_key(provenance.get("session_id")),
        _stable_token_key(provenance.get("timestamp")),
        _stable_token_key(provenance.get("observation_id")),
        provenance.get("route_type", -1),
        provenance.get("source_hop_index", -1),
        provenance.get("target_hop_index", -1),
    )


def _finite_number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _identity_status(candidate_count):
    if candidate_count == 1:
        return "unique_match"
    if candidate_count > 1:
        return "ambiguous"
    return "unknown"


def _observation_signature(row, payload_hex):
    session_id = row.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        session_id = None
    timestamp = _safe_token(row.get("ts"))
    return (
        session_id,
        timestamp,
        _finite_number(row.get("lat")),
        _finite_number(row.get("lon")),
        _finite_number(row.get("rssi")),
        _finite_number(row.get("snr")),
        _safe_token(row.get("node_id")),
        sha256(payload_hex.lower().encode("utf-8")).digest(),
    )


def extract_connectivity_evidence(observations, repeaters):
    """Return possible directed repeater adjacencies from supported flood routes.

    Only route types 0 and 1 are processed, matching the existing coverage
    classifier. An edge is emitted only for two adjacent hashes that each map
    to exactly one repeater in the supplied directory. Ambiguous or unknown
    hops are retained in the route output and break adjacency; they are never
    skipped to connect more distant hops.

    Exact duplicate observation records are grouped, with their additional row
    IDs recorded separately. Counts describe observation evidence, not
    independent RF transmissions.
    """
    if (
        isinstance(observations, (str, bytes, Mapping))
        or not isinstance(observations, Iterable)
    ):
        raise TypeError("observations must be an iterable of observation mappings")

    prepared_index = prepare_repeater_index(repeaters)
    if len(prepared_index.public_keys) > MAX_CONNECTIVITY_REPEATERS:
        raise ValueError(
            "repeaters exceeds the "
            f"{MAX_CONNECTIVITY_REPEATERS} item limit"
        )

    diagnostics = {
        "observations_scanned": 0,
        "invalid_observation_count": 0,
        "non_packet_observation_count": 0,
        "malformed_route_count": 0,
        "unsupported_route_type_count": 0,
        "duplicate_observation_count": 0,
        "supported_route_observation_count": 0,
        "decoded_route_hop_count": 0,
        "unresolved_hop_count": 0,
        "ambiguous_hop_count": 0,
        "unknown_hop_count": 0,
        "self_adjacency_count": 0,
        "inferred_adjacency_occurrence_count": 0,
    }
    routes = []
    adjacency_by_keys = {}
    seen_observations = {}
    candidate_reference_count = 0

    for row_index, row in enumerate(observations):
        if row_index >= MAX_CONNECTIVITY_OBSERVATIONS:
            raise ValueError(
                "observations exceeds the "
                f"{MAX_CONNECTIVITY_OBSERVATIONS} item limit"
            )
        diagnostics["observations_scanned"] += 1
        if not isinstance(row, Mapping):
            diagnostics["invalid_observation_count"] += 1
            continue
        if "kind" in row and row.get("kind") != "packet":
            diagnostics["non_packet_observation_count"] += 1
            continue

        payload_hex = row.get("payload_hex")
        route = decode_route(payload_hex)
        if route is None:
            diagnostics["malformed_route_count"] += 1
            continue

        route_hops = route["hops"]
        diagnostics["decoded_route_hop_count"] += len(route_hops)
        if (
            diagnostics["decoded_route_hop_count"]
            > MAX_CONNECTIVITY_ROUTE_HOPS
        ):
            raise ValueError(
                "analysis exceeds the "
                f"{MAX_CONNECTIVITY_ROUTE_HOPS} route-hop limit"
            )

        if route["route_type"] not in (0, 1):
            diagnostics["unsupported_route_type_count"] += 1
            continue

        signature = _observation_signature(row, payload_hex)
        previous = seen_observations.get(signature)
        if previous is not None:
            diagnostics["duplicate_observation_count"] += 1
            duplicate_id = _safe_token(row.get("id"))
            primary_id = previous["observation_id"]
            if duplicate_id is not None and duplicate_id != primary_id:
                duplicate_ids = previous["duplicate_observation_ids"]
                if duplicate_id not in duplicate_ids:
                    if (
                        primary_id is None
                        or _stable_token_key(duplicate_id)
                        < _stable_token_key(primary_id)
                    ):
                        if primary_id is not None:
                            duplicate_ids.append(primary_id)
                        previous["observation_id"] = duplicate_id
                        previous["route_record"]["observation_id"] = duplicate_id
                        for item in previous["provenance"]:
                            item["observation_id"] = duplicate_id
                    else:
                        duplicate_ids.append(duplicate_id)
                    duplicate_ids.sort(key=_stable_token_key)
            continue

        width = route["width"]
        hops = []
        for hop_index, hash_value in enumerate(route_hops):
            candidates = list(prepared_index.candidate_keys(width, hash_value))
            candidate_reference_count += len(candidates)
            if candidate_reference_count > MAX_CONNECTIVITY_CANDIDATE_REFERENCES:
                raise ValueError(
                    "candidate identities exceed the "
                    f"{MAX_CONNECTIVITY_CANDIDATE_REFERENCES} reference limit"
                )
            status = _identity_status(len(candidates))
            if status != "unique_match":
                diagnostics["unresolved_hop_count"] += 1
                diagnostics[
                    "ambiguous_hop_count"
                    if status == "ambiguous"
                    else "unknown_hop_count"
                ] += 1
            hops.append({
                "hop_index": hop_index,
                "hash": hash_value,
                "hash_width_bytes": width,
                "identity_status": status,
                "candidate_count": len(candidates),
                "candidate_repeater_keys": candidates,
            })

        duplicate_ids = []
        provenance = {
            "observation_id": _safe_token(row.get("id")),
            "session_id": _safe_token(row.get("session_id")),
            "timestamp": _safe_token(row.get("ts")),
        }
        route_record = {
            **provenance,
            "duplicate_observation_ids": duplicate_ids,
            "route_type": route["route_type"],
            "hash_width_bytes": width,
            "hops": hops,
        }
        routes.append(route_record)
        seen_observations[signature] = {
            "observation_id": route_record["observation_id"],
            "duplicate_observation_ids": duplicate_ids,
            "route_record": route_record,
            "provenance": [],
        }
        diagnostics["supported_route_observation_count"] += 1

        observation_edge_keys = set()
        for source_hop, target_hop in zip(hops, hops[1:]):
            if (
                source_hop["identity_status"] != "unique_match"
                or target_hop["identity_status"] != "unique_match"
            ):
                continue
            source_key = source_hop["candidate_repeater_keys"][0]
            target_key = target_hop["candidate_repeater_keys"][0]
            if source_key == target_key:
                diagnostics["self_adjacency_count"] += 1
                continue

            edge_key = (source_key, target_key)
            edge = adjacency_by_keys.setdefault(edge_key, {
                "source_public_key": source_key,
                "target_public_key": target_key,
                "evidence_type": ADJACENCY_EVIDENCE_TYPE,
                "observation_count": 0,
                "adjacency_occurrence_count": 0,
                "distinct_session_count": 0,
                "independent_transmission_count": None,
                "independent_transmission_count_available": False,
                "independent_transmission_count_reason": (
                    INDEPENDENT_TRANSMISSION_COUNT_REASON
                ),
                "_sessions": set(),
                "provenance": [],
            })
            if edge_key not in observation_edge_keys:
                edge["observation_count"] += 1
                observation_edge_keys.add(edge_key)
                session_id = row.get("session_id")
                if isinstance(session_id, str) and session_id:
                    edge["_sessions"].add(session_id)
            edge["adjacency_occurrence_count"] += 1
            diagnostics["inferred_adjacency_occurrence_count"] += 1
            edge_provenance = {
                **provenance,
                "duplicate_observation_ids": duplicate_ids,
                "route_type": route["route_type"],
                "source_hop_index": source_hop["hop_index"],
                "source_hash": source_hop["hash"],
                "source_hash_width_bytes": source_hop["hash_width_bytes"],
                "source_candidate_count": source_hop["candidate_count"],
                "target_hop_index": target_hop["hop_index"],
                "target_hash": target_hop["hash"],
                "target_hash_width_bytes": target_hop["hash_width_bytes"],
                "target_candidate_count": target_hop["candidate_count"],
            }
            edge["provenance"].append(edge_provenance)
            seen_observations[signature]["provenance"].append(edge_provenance)

    adjacencies = []
    for edge_key in sorted(adjacency_by_keys):
        edge = adjacency_by_keys[edge_key]
        edge["distinct_session_count"] = len(edge.pop("_sessions"))
        edge["provenance"].sort(key=_provenance_sort_key)
        adjacencies.append(edge)

    routes.sort(key=lambda route: (
        _provenance_sort_key({
            **route,
            "source_hop_index": -1,
            "target_hop_index": -1,
        }),
        route["hash_width_bytes"],
        tuple(hop["hash"] for hop in route["hops"]),
    ))

    return {
        "evidence_type": ADJACENCY_EVIDENCE_TYPE,
        "interpretation": (
            "These are inferred route-hash adjacencies, not verified radio "
            "connectivity. No edge is inferred between the final route hash "
            "and the WarDriver receiver."
        ),
        "receiver_to_repeater_edges_inferred": False,
        "independent_transmission_count_available": False,
        "independent_transmission_count_reason": (
            INDEPENDENT_TRANSMISSION_COUNT_REASON
        ),
        "routes": routes,
        "adjacencies": adjacencies,
        "diagnostics": diagnostics,
    }
