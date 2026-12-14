"""Build a sparse, provenance-preserving graph of inferred route evidence.

Edges describe adjacent, uniquely resolved hashes in supported flood routes.
They are not verified radio links, and their counts are not transmission counts.
"""

import math
import re
from collections.abc import Iterable, Mapping

from network.connectivity_evidence import (
    ADJACENCY_EVIDENCE_TYPE,
    MAX_CONNECTIVITY_CANDIDATE_REFERENCES,
    MAX_CONNECTIVITY_OBSERVATIONS,
    MAX_CONNECTIVITY_REPEATERS,
    MAX_CONNECTIVITY_ROUTE_HOPS,
)

MAX_GRAPH_OBSERVATIONS = MAX_CONNECTIVITY_OBSERVATIONS
MAX_GRAPH_ROUTES = MAX_CONNECTIVITY_OBSERVATIONS
MAX_GRAPH_ROUTE_HOPS = MAX_CONNECTIVITY_ROUTE_HOPS
MAX_GRAPH_NODES = MAX_CONNECTIVITY_REPEATERS
MAX_GRAPH_EDGES = MAX_CONNECTIVITY_ROUTE_HOPS
MAX_GRAPH_CANDIDATE_REFERENCES = MAX_CONNECTIVITY_CANDIDATE_REFERENCES
MAX_GRAPH_PROVENANCE_RECORDS = MAX_CONNECTIVITY_ROUTE_HOPS * 2
MAX_GRAPH_OUTPUT_RECORDS = 500_000
MAX_GRAPH_PROVENANCE_TEXT_CHARS = 256
MAX_GRAPH_DIAGNOSTIC_REPEATER_KEYS = 500
MAX_GRAPH_NEIGHBOR_KEYS_PER_REPEATER = 10

_PUBLIC_KEY_PATTERN = re.compile(r"[a-fA-F0-9]{64}\Z")
_IDENTITY_STATUSES = {"unique_match", "ambiguous", "unknown"}
_EVIDENCE_MODEL = {
    "inferred_route_relationship": {
        "available": True,
        "description": (
            "Adjacent uniquely matched hashes in an ordered flood route; "
            "inferred, not verified radio connectivity."
        ),
    },
    "observed_neighbour_relationship": {
        "available": False,
        "description": "No authenticated neighbour snapshots are supplied.",
    },
    "predicted_rf_relationship": {
        "available": False,
        "description": "No predicted RF edges are supplied to this graph.",
    },
    "unknown_connectivity": {
        "available": True,
        "description": (
            "No inferred route edge is established for this directory "
            "candidate in the supplied evidence."
        ),
    },
}


def _token(value, name):
    if isinstance(value, str):
        if len(value) > MAX_GRAPH_PROVENANCE_TEXT_CHARS:
            raise ValueError(f"{name} exceeds the provenance text limit")
        return value
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    raise ValueError(f"{name} must be a JSON scalar")


def _token_sort_key(value):
    if value is None:
        return ("", "")
    return (type(value).__name__, str(value))


def _public_key(value, name):
    if not isinstance(value, str) or not _PUBLIC_KEY_PATTERN.fullmatch(value):
        raise ValueError(f"{name} must be a 32-byte public key in hex")
    return value.lower()


def _status_for_count(count):
    if count == 0:
        return "unknown"
    if count == 1:
        return "unique_match"
    return "ambiguous"


def _provenance_sort_key(provenance):
    return (
        _token_sort_key(provenance.get("session_id")),
        _token_sort_key(provenance.get("timestamp")),
        _token_sort_key(provenance.get("observation_id")),
        provenance.get("route_type", -1),
        provenance.get("source_hop_index", provenance.get("hop_index", -1)),
        provenance.get("target_hop_index", -1),
    )


def build_connectivity_graph(connectivity_evidence):
    """Build a bounded sparse graph from ``extract_connectivity_evidence`` output.

    The route records are revalidated and adjacent hops are evaluated again so
    an edge cannot be introduced solely by a pre-aggregated edge summary.
    """
    if not isinstance(connectivity_evidence, Mapping):
        raise TypeError("connectivity_evidence must be a mapping")
    if connectivity_evidence.get("evidence_type") != ADJACENCY_EVIDENCE_TYPE:
        raise ValueError("unsupported connectivity evidence type")

    diagnostics = connectivity_evidence.get("diagnostics")
    if not isinstance(diagnostics, Mapping):
        raise ValueError("connectivity evidence diagnostics are required")
    input_observation_count = diagnostics.get("observations_scanned")
    if (
        isinstance(input_observation_count, bool)
        or not isinstance(input_observation_count, int)
        or input_observation_count < 0
    ):
        raise ValueError("observations_scanned must be a non-negative integer")
    if input_observation_count > MAX_GRAPH_OBSERVATIONS:
        raise ValueError(
            f"observations exceed the {MAX_GRAPH_OBSERVATIONS} item limit"
        )

    routes = connectivity_evidence.get("routes")
    if not isinstance(routes, (list, tuple)):
        raise ValueError("connectivity evidence routes must be a list")
    if len(routes) > MAX_GRAPH_ROUTES:
        raise ValueError(f"routes exceed the {MAX_GRAPH_ROUTES} item limit")
    if (
        diagnostics.get("supported_route_observation_count") != len(routes)
    ):
        raise ValueError("supported route count does not match route records")

    nodes_by_key = {}
    edges_by_pair = {}
    unresolved_hops = []
    unresolved_adjacencies = []
    route_hop_count = 0
    candidate_reference_count = 0
    provenance_record_count = 0
    output_record_count = 0
    duplicate_id_reference_count = 0

    def add_output_records(count=1):
        nonlocal output_record_count
        output_record_count += count
        if output_record_count > MAX_GRAPH_OUTPUT_RECORDS:
            raise ValueError(
                f"graph output exceeds the {MAX_GRAPH_OUTPUT_RECORDS} record limit"
            )

    def add_provenance_record(additional_records=0):
        nonlocal provenance_record_count
        provenance_record_count += 1
        if provenance_record_count > MAX_GRAPH_PROVENANCE_RECORDS:
            raise ValueError(
                "graph provenance exceeds the "
                f"{MAX_GRAPH_PROVENANCE_RECORDS} record limit"
            )
        add_output_records(1 + additional_records)

    def preserve_duplicate_ids(route):
        nonlocal duplicate_id_reference_count
        duplicate_ids = route.get("duplicate_observation_ids", [])
        if not isinstance(duplicate_ids, (list, tuple)):
            raise ValueError("duplicate_observation_ids must be a list")
        duplicate_id_reference_count += len(duplicate_ids)
        if duplicate_id_reference_count > MAX_GRAPH_OBSERVATIONS:
            raise ValueError(
                "duplicate observation provenance exceeds the "
                f"{MAX_GRAPH_OBSERVATIONS} ID limit"
            )
        normalized = [_token(value, "duplicate observation ID") for value in duplicate_ids]
        return normalized

    for route in routes:
        if not isinstance(route, Mapping):
            raise ValueError("route records must be mappings")
        route_type = route.get("route_type")
        if (
            isinstance(route_type, bool)
            or not isinstance(route_type, int)
            or route_type not in (0, 1)
        ):
            raise ValueError("only supported flood route types 0 and 1 are accepted")
        width = route.get("hash_width_bytes")
        if (
            isinstance(width, bool)
            or not isinstance(width, int)
            or width not in (1, 2, 3)
        ):
            raise ValueError("route hash width must be 1, 2, or 3 bytes")

        session_id = _token(route.get("session_id"), "session ID")
        if session_id == "":
            session_id = None
        base_provenance = {
            "observation_id": _token(route.get("observation_id"), "observation ID"),
            "session_id": session_id,
            "timestamp": _token(route.get("timestamp"), "timestamp"),
            "duplicate_observation_ids": preserve_duplicate_ids(route),
            "route_type": route_type,
        }
        route_hops = route.get("hops")
        if not isinstance(route_hops, (list, tuple)):
            raise ValueError("route hops must be a list")
        route_hop_count += len(route_hops)
        if route_hop_count > MAX_GRAPH_ROUTE_HOPS:
            raise ValueError(
                f"route hops exceed the {MAX_GRAPH_ROUTE_HOPS} item limit"
            )

        hops = []
        for expected_index, hop in enumerate(route_hops):
            if not isinstance(hop, Mapping):
                raise ValueError("route hops must be mappings")
            hop_index = hop.get("hop_index")
            if (
                isinstance(hop_index, bool)
                or not isinstance(hop_index, int)
                or hop_index != expected_index
            ):
                raise ValueError("route hop indexes must be contiguous and ordered")
            hash_value = hop.get("hash")
            if (
                not isinstance(hash_value, str)
                or len(hash_value) != width * 2
                or not re.fullmatch(r"[a-fA-F0-9]+", hash_value)
            ):
                raise ValueError("route hash does not match its declared width")
            candidates = hop.get("candidate_repeater_keys")
            if not isinstance(candidates, (list, tuple)):
                raise ValueError("candidate_repeater_keys must be a list")
            candidate_keys = [
                _public_key(key, "candidate public key")
                for key in candidates
            ]
            if len(set(candidate_keys)) != len(candidate_keys):
                raise ValueError("candidate repeater keys must be unique")
            candidate_keys.sort()
            if any(
                not key.startswith(hash_value.lower())
                for key in candidate_keys
            ):
                raise ValueError("candidate repeater key does not match route hash")
            candidate_reference_count += len(candidate_keys)
            if candidate_reference_count > MAX_GRAPH_CANDIDATE_REFERENCES:
                raise ValueError(
                    "candidate identities exceed the "
                    f"{MAX_GRAPH_CANDIDATE_REFERENCES} reference limit"
                )
            candidate_count = hop.get("candidate_count")
            if (
                isinstance(candidate_count, bool)
                or not isinstance(candidate_count, int)
                or candidate_count != len(candidate_keys)
            ):
                raise ValueError("candidate count does not match candidate keys")
            status = hop.get("identity_status")
            if (
                not isinstance(status, str)
                or status not in _IDENTITY_STATUSES
                or status != _status_for_count(candidate_count)
            ):
                raise ValueError("hop identity status does not match its candidates")
            hop_width = hop.get("hash_width_bytes")
            if (
                isinstance(hop_width, bool)
                or not isinstance(hop_width, int)
                or hop_width != width
            ):
                raise ValueError("hop hash width does not match its route")

            for key in candidate_keys:
                if key not in nodes_by_key:
                    if len(nodes_by_key) >= MAX_GRAPH_NODES:
                        raise ValueError(
                            f"graph nodes exceed the {MAX_GRAPH_NODES} item limit"
                        )
                    nodes_by_key[key] = {
                        "public_key": key,
                        "identity_basis": "route_hash_directory_candidate",
                        "active_status": "unknown",
                        "connectivity_status": "unknown",
                        "unique_hash_match_occurrences": 0,
                        "ambiguous_candidate_occurrences": 0,
                        "inferred_in_degree": 0,
                        "inferred_out_degree": 0,
                    }
                    add_output_records()
                count_field = (
                    "unique_hash_match_occurrences"
                    if status == "unique_match"
                    else "ambiguous_candidate_occurrences"
                )
                if status != "unknown":
                    nodes_by_key[key][count_field] += 1

            normalized_hop = {
                "hop_index": expected_index,
                "hash": hash_value.lower(),
                "hash_width_bytes": width,
                "identity_status": status,
                "candidate_count": candidate_count,
                "candidate_repeater_keys": candidate_keys,
            }
            hops.append(normalized_hop)
            if status != "unique_match":
                add_provenance_record(
                    len(base_provenance["duplicate_observation_ids"])
                    + candidate_count
                )
                unresolved_hops.append({
                    **base_provenance,
                    "hop_index": expected_index,
                    "hash": normalized_hop["hash"],
                    "hash_width_bytes": width,
                    "identity_status": status,
                    "candidate_count": candidate_count,
                    "candidate_repeater_keys": candidate_keys,
                })

        route_edge_keys = set()
        for source_hop, target_hop in zip(hops, hops[1:]):
            source_status = source_hop["identity_status"]
            target_status = target_hop["identity_status"]
            if source_status != "unique_match" or target_status != "unique_match":
                if "unknown" in (source_status, target_status):
                    reason = "unknown_hash_prevents_adjacency_resolution"
                else:
                    reason = "ambiguous_hash_prevents_adjacency_resolution"
                add_provenance_record(
                    len(base_provenance["duplicate_observation_ids"])
                )
                unresolved_adjacencies.append({
                    **base_provenance,
                    "reason": reason,
                    "source_hop_index": source_hop["hop_index"],
                    "source_hash": source_hop["hash"],
                    "source_hash_width_bytes": source_hop["hash_width_bytes"],
                    "source_identity_status": source_status,
                    "source_candidate_count": source_hop["candidate_count"],
                    "target_hop_index": target_hop["hop_index"],
                    "target_hash": target_hop["hash"],
                    "target_hash_width_bytes": target_hop["hash_width_bytes"],
                    "target_identity_status": target_status,
                    "target_candidate_count": target_hop["candidate_count"],
                    "evidence_type": "unresolved_route_adjacency",
                })
                continue

            source_key = source_hop["candidate_repeater_keys"][0]
            target_key = target_hop["candidate_repeater_keys"][0]
            if source_key == target_key:
                add_provenance_record(
                    len(base_provenance["duplicate_observation_ids"])
                )
                unresolved_adjacencies.append({
                    **base_provenance,
                    "reason": "same_repeater_at_consecutive_route_positions",
                    "source_hop_index": source_hop["hop_index"],
                    "source_hash": source_hop["hash"],
                    "source_hash_width_bytes": source_hop["hash_width_bytes"],
                    "source_identity_status": source_status,
                    "source_candidate_count": source_hop["candidate_count"],
                    "target_hop_index": target_hop["hop_index"],
                    "target_hash": target_hop["hash"],
                    "target_hash_width_bytes": target_hop["hash_width_bytes"],
                    "target_identity_status": target_status,
                    "target_candidate_count": target_hop["candidate_count"],
                    "evidence_type": "unresolved_route_adjacency",
                })
                continue

            edge_key = (source_key, target_key)
            edge = edges_by_pair.get(edge_key)
            if edge is None:
                if len(edges_by_pair) >= MAX_GRAPH_EDGES:
                    raise ValueError(
                        f"graph edges exceed the {MAX_GRAPH_EDGES} item limit"
                    )
                edge = {
                    "source_public_key": source_key,
                    "target_public_key": target_key,
                    "evidence_type": "inferred_route_relationship",
                    "connectivity_status": "inferred_not_verified",
                    "evidence_observation_count": 0,
                    "adjacency_occurrence_count": 0,
                    "distinct_session_count": 0,
                    "independent_transmission_count": None,
                    "independent_transmission_count_available": False,
                    "_session_counts": {},
                    "provenance": [],
                }
                edges_by_pair[edge_key] = edge
                add_output_records()
            if edge_key not in route_edge_keys:
                edge["evidence_observation_count"] += 1
                route_edge_keys.add(edge_key)
                session_id = base_provenance["session_id"]
                edge["_session_counts"][session_id] = (
                    edge["_session_counts"].get(session_id, 0) + 1
                )
            edge["adjacency_occurrence_count"] += 1
            provenance = {
                **base_provenance,
                "source_hop_index": source_hop["hop_index"],
                "source_hash": source_hop["hash"],
                "source_hash_width_bytes": source_hop["hash_width_bytes"],
                "source_candidate_count": source_hop["candidate_count"],
                "target_hop_index": target_hop["hop_index"],
                "target_hash": target_hop["hash"],
                "target_hash_width_bytes": target_hop["hash_width_bytes"],
                "target_candidate_count": target_hop["candidate_count"],
            }
            add_provenance_record(
                len(base_provenance["duplicate_observation_ids"])
            )
            edge["provenance"].append(provenance)

    directed_edges = []
    for pair in sorted(edges_by_pair):
        edge = edges_by_pair[pair]
        source_key, target_key = pair
        nodes_by_key[source_key]["inferred_out_degree"] += 1
        nodes_by_key[target_key]["inferred_in_degree"] += 1
        nodes_by_key[source_key]["connectivity_status"] = (
            "inferred_route_relationship_present"
        )
        nodes_by_key[target_key]["connectivity_status"] = (
            "inferred_route_relationship_present"
        )
        session_counts = [
            {"session_id": session_id, "route_observation_count": count}
            for session_id, count in sorted(
                edge.pop("_session_counts").items(),
                key=lambda item: _token_sort_key(item[0]),
            )
        ]
        edge["distinct_session_count"] = sum(
            1 for entry in session_counts if entry["session_id"] is not None
        )
        edge["evidence_counts_by_session"] = session_counts
        edge["provenance"].sort(key=_provenance_sort_key)
        add_output_records(len(session_counts))
        directed_edges.append(edge)

    unresolved_hops.sort(key=_provenance_sort_key)
    unresolved_adjacencies.sort(key=_provenance_sort_key)

    nodes = [nodes_by_key[key] for key in sorted(nodes_by_key)]
    return {
        "graph_type": "sparse_connectivity_evidence_graph",
        "radio_connectivity_verified": False,
        "independent_transmission_count_available": False,
        "interpretation": (
            "Directed edges are inferred route-hash adjacencies, not verified "
            "radio links or proof that a directory repeater is active. Counts "
            "refer to deduplicated route observations, not independent "
            "transmissions."
        ),
        "evidence_types": {
            name: details.copy()
            for name, details in _EVIDENCE_MODEL.items()
        },
        "component_scope": (
            "Weak components include only nodes incident to inferred edges; "
            "candidate-only nodes remain connectivity-unknown."
        ),
        "nodes": nodes,
        "directed_edges": directed_edges,
        "unresolved_hops": unresolved_hops,
        "unresolved_adjacencies": unresolved_adjacencies,
        "diagnostics": {
            "input_observation_count": input_observation_count,
            "supported_unique_route_count": len(routes),
            "route_hop_count": route_hop_count,
            "candidate_reference_count": candidate_reference_count,
            "inferred_edge_count": len(directed_edges),
            "unresolved_hop_count": len(unresolved_hops),
            "unresolved_adjacency_count": len(unresolved_adjacencies),
            "provenance_record_count": provenance_record_count,
            "output_record_count": output_record_count,
            "unknown_connectivity_node_count": sum(
                node["connectivity_status"] == "unknown" for node in nodes
            ),
        },
    }


def _validate_graph(graph):
    if not isinstance(graph, Mapping):
        raise TypeError("graph must be a mapping")
    if graph.get("graph_type") != "sparse_connectivity_evidence_graph":
        raise ValueError("unsupported connectivity graph")


def nodes_with_inferred_connections(graph):
    """Return sorted full public keys incident to at least one inferred edge."""
    _validate_graph(graph)
    return sorted({
        edge["source_public_key"]
        for edge in graph["directed_edges"]
    } | {
        edge["target_public_key"]
        for edge in graph["directed_edges"]
    })


def incoming_relationships(graph, public_key):
    """Return directed inferred edges whose target is ``public_key``."""
    _validate_graph(graph)
    key = _public_key(public_key, "public key")
    return [
        edge for edge in graph["directed_edges"]
        if edge["target_public_key"] == key
    ]


def outgoing_relationships(graph, public_key):
    """Return directed inferred edges whose source is ``public_key``."""
    _validate_graph(graph)
    key = _public_key(public_key, "public key")
    return [
        edge for edge in graph["directed_edges"]
        if edge["source_public_key"] == key
    ]


def weakly_connected_components(graph):
    """Return weak components of inferred-edge endpoints, not active nodes."""
    _validate_graph(graph)
    adjacency = {}
    for edge in graph["directed_edges"]:
        source = edge["source_public_key"]
        target = edge["target_public_key"]
        adjacency.setdefault(source, set()).add(target)
        adjacency.setdefault(target, set()).add(source)

    components = []
    unseen = set(adjacency)
    while unseen:
        root = min(unseen)
        stack = [root]
        component = set()
        while stack:
            current = stack.pop()
            if current in component:
                continue
            component.add(current)
            unseen.discard(current)
            stack.extend(sorted(adjacency[current] - component, reverse=True))
        components.append({
            "label": "component_of_inferred_evidence_graph",
            "public_keys": sorted(component),
        })
    components.sort(key=lambda item: item["public_keys"])
    return components


def evidence_counts_by_session(graph):
    """Aggregate route-observation support and adjacency occurrences per session."""
    _validate_graph(graph)
    counts = {}
    for edge in graph["directed_edges"]:
        for item in edge["evidence_counts_by_session"]:
            session_id = item["session_id"]
            entry = counts.setdefault(session_id, {
                "session_id": session_id,
                "edge_support_observation_count": 0,
                "adjacency_occurrence_count": 0,
            })
            entry["edge_support_observation_count"] += item[
                "route_observation_count"
            ]
        for provenance in edge["provenance"]:
            entry = counts.setdefault(provenance["session_id"], {
                "session_id": provenance["session_id"],
                "edge_support_observation_count": 0,
                "adjacency_occurrence_count": 0,
            })
            entry["adjacency_occurrence_count"] += 1
    return [
        counts[session_id]
        for session_id in sorted(counts, key=_token_sort_key)
    ]


def unresolved_adjacency_counts(graph):
    """Return unresolved consecutive-hop counts, grouped by reason and session."""
    _validate_graph(graph)
    by_reason = {}
    by_session = {}
    for item in graph["unresolved_adjacencies"]:
        reason = item["reason"]
        by_reason[reason] = by_reason.get(reason, 0) + 1
        session_id = item["session_id"]
        by_session[session_id] = by_session.get(session_id, 0) + 1
    return {
        "total": len(graph["unresolved_adjacencies"]),
        "by_reason": [
            {"reason": reason, "count": by_reason[reason]}
            for reason in sorted(by_reason)
        ],
        "by_session": [
            {"session_id": session_id, "count": by_session[session_id]}
            for session_id in sorted(by_session, key=_token_sort_key)
        ],
    }


def summarize_repeater_connectivity(graph, public_keys):
    """Return bounded, exact-key connectivity summaries for selected directory entries."""
    _validate_graph(graph)
    if (
        isinstance(public_keys, (str, bytes, Mapping))
        or not isinstance(public_keys, Iterable)
    ):
        raise TypeError("public_keys must be an iterable of full public keys")

    selected_set = set()
    input_count = 0
    for raw_key in public_keys:
        input_count += 1
        if input_count > MAX_GRAPH_DIAGNOSTIC_REPEATER_KEYS:
            raise ValueError(
                "repeater summaries exceed the "
                f"{MAX_GRAPH_DIAGNOSTIC_REPEATER_KEYS} item limit"
            )
        selected_set.add(_public_key(raw_key, "public key"))
    selected_keys = sorted(selected_set)

    selected = set(selected_keys)
    nodes = {
        node["public_key"]: node
        for node in graph["nodes"]
        if node["public_key"] in selected
    }
    incoming = {key: [] for key in selected_keys}
    outgoing = {key: [] for key in selected_keys}
    sessions_by_key = {key: set() for key in selected_keys}

    for edge in graph["directed_edges"]:
        source = edge["source_public_key"]
        target = edge["target_public_key"]
        if source in selected:
            outgoing[source].append(edge)
        if target in selected:
            incoming[target].append(edge)
        for session_evidence in edge["evidence_counts_by_session"]:
            session_id = session_evidence["session_id"]
            if session_id is None:
                continue
            if source in selected:
                sessions_by_key[source].add(session_id)
            if target in selected:
                sessions_by_key[target].add(session_id)

    component_by_key = {}
    for component_index, component in enumerate(
        weakly_connected_components(graph),
        1,
    ):
        component_id = f"inferred-component-{component_index}"
        for key in component["public_keys"]:
            if key in selected:
                component_by_key[key] = component_id

    summaries = []
    neighbor_limit = MAX_GRAPH_NEIGHBOR_KEYS_PER_REPEATER
    for key in selected_keys:
        node = nodes.get(key)
        unique_occurrences = (
            node["unique_hash_match_occurrences"] if node else 0
        )
        ambiguous_occurrences = (
            node["ambiguous_candidate_occurrences"] if node else 0
        )
        if unique_occurrences:
            route_hash_status = "unique_hash_match_observed"
        elif ambiguous_occurrences:
            route_hash_status = "ambiguous_candidate_only"
        else:
            route_hash_status = "not_seen_in_scanned_route_evidence"

        incoming_neighbors = sorted({
            edge["source_public_key"] for edge in incoming[key]
        })
        outgoing_neighbors = sorted({
            edge["target_public_key"] for edge in outgoing[key]
        })
        incoming_observations = sum(
            edge["evidence_observation_count"] for edge in incoming[key]
        )
        outgoing_observations = sum(
            edge["evidence_observation_count"] for edge in outgoing[key]
        )
        summaries.append({
            "public_key": key,
            "appears_in_route_hash_evidence": node is not None,
            "route_hash_evidence_status": route_hash_status,
            "unique_hash_match_occurrences": unique_occurrences,
            "ambiguous_candidate_occurrences": ambiguous_occurrences,
            "directory_only": node is None,
            "active_status": "unknown",
            "connectivity_status": (
                "inferred_relationships_present"
                if incoming[key] or outgoing[key]
                else "unknown"
            ),
            "inferred_component_id": component_by_key.get(key),
            "incoming_relationship_count": len(incoming_neighbors),
            "incoming_repeater_public_keys": incoming_neighbors[:neighbor_limit],
            "incoming_relationships_omitted": max(
                0, len(incoming_neighbors) - neighbor_limit
            ),
            "incoming_evidence_observation_count": incoming_observations,
            "outgoing_relationship_count": len(outgoing_neighbors),
            "outgoing_repeater_public_keys": outgoing_neighbors[:neighbor_limit],
            "outgoing_relationships_omitted": max(
                0, len(outgoing_neighbors) - neighbor_limit
            ),
            "outgoing_evidence_observation_count": outgoing_observations,
            "incident_edge_evidence_observation_count": (
                incoming_observations + outgoing_observations
            ),
            "distinct_session_count": len(sessions_by_key[key]),
            "independent_transmission_count": None,
            "independent_transmission_count_available": False,
        })
    return summaries
