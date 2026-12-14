import unittest
from unittest import mock

from network.connectivity_evidence import extract_connectivity_evidence
from network.connectivity_graph import (
    MAX_GRAPH_DIAGNOSTIC_REPEATER_KEYS,
    MAX_GRAPH_NEIGHBOR_KEYS_PER_REPEATER,
    build_connectivity_graph,
    evidence_counts_by_session,
    incoming_relationships,
    nodes_with_inferred_connections,
    outgoing_relationships,
    summarize_repeater_connectivity,
    unresolved_adjacency_counts,
    weakly_connected_components,
)


REPEATER_A = "112233" + "aa" * 29
REPEATER_B = "445566" + "bb" * 29
REPEATER_C = "778899" + "cc" * 29
REPEATER_D = "99aabb" + "dd" * 29
ETA1_BASE = "828f55" + "11" * 29
OTHER_82 = "82" + "22" * 31


def route_packet(hops, width=3, route_type=1, payload=b"\x00"):
    header = bytes([route_type]) + (
        b"\x11\x22\x33\x44" if route_type in (0, 3) else b""
    )
    path_length = ((width - 1) << 6) | len(hops)
    return (
        header
        + bytes([path_length])
        + b"".join(bytes.fromhex(value) for value in hops)
        + payload
    ).hex()


def observation(payload_hex, **overrides):
    row = {
        "id": 1,
        "kind": "packet",
        "session_id": "survey-a",
        "ts": "2026-01-02T03:04:05Z",
        "lat": 51.5,
        "lon": -1.5,
        "rssi": -90,
        "snr": 4,
        "node_id": "receiver-a",
        "payload_hex": payload_hex,
    }
    row.update(overrides)
    return row


def make_graph(rows, repeaters):
    return build_connectivity_graph(
        extract_connectivity_evidence(rows, repeaters)
    )


class ConnectivityGraphTests(unittest.TestCase):
    def test_selected_repeater_summaries_are_exact_bounded_and_inferred(self):
        targets = [
            f"{index:06x}" + f"{index:02x}" * 29
            for index in range(MAX_GRAPH_NEIGHBOR_KEYS_PER_REPEATER + 1)
        ]
        repeaters = [{"public_key": REPEATER_A}] + [
            {"public_key": key} for key in targets
        ]
        rows = [
            observation(
                route_packet([REPEATER_A[:6], key[:6]]),
                id=index,
                session_id="survey-a",
                ts=f"t{index}",
            )
            for index, key in enumerate(targets, 1)
        ]
        graph = make_graph(rows, repeaters)

        summaries = summarize_repeater_connectivity(
            graph, [REPEATER_A.upper(), *targets]
        )
        by_key = {summary["public_key"]: summary for summary in summaries}
        source = by_key[REPEATER_A]

        self.assertEqual(source["public_key"], REPEATER_A)
        self.assertEqual(source["route_hash_evidence_status"], "unique_hash_match_observed")
        self.assertEqual(source["outgoing_relationship_count"], len(targets))
        self.assertEqual(
            len(source["outgoing_repeater_public_keys"]),
            MAX_GRAPH_NEIGHBOR_KEYS_PER_REPEATER,
        )
        self.assertEqual(source["outgoing_relationships_omitted"], 1)
        self.assertEqual(source["distinct_session_count"], 1)
        self.assertIsNone(source["independent_transmission_count"])
        self.assertEqual(source["active_status"], "unknown")
        self.assertEqual(len(summaries), len(targets) + 1)

    def test_selected_repeater_summary_input_limit_is_enforced(self):
        graph = make_graph([], [])
        public_keys = [
            f"{index:064x}"
            for index in range(MAX_GRAPH_DIAGNOSTIC_REPEATER_KEYS + 1)
        ]

        with self.assertRaisesRegex(ValueError, "repeater summaries exceed"):
            summarize_repeater_connectivity(graph, public_keys)

    def test_three_repeater_route_builds_ordered_directed_edges_and_queries(self):
        payload = route_packet(
            [REPEATER_A[:6], REPEATER_B[:6], REPEATER_C[:6]]
        )
        graph = make_graph(
            [observation(payload)],
            [
                {"public_key": REPEATER_A},
                {"public_key": REPEATER_B},
                {"public_key": REPEATER_C},
            ],
        )

        self.assertEqual(
            [
                (edge["source_public_key"], edge["target_public_key"])
                for edge in graph["directed_edges"]
            ],
            [(REPEATER_A, REPEATER_B), (REPEATER_B, REPEATER_C)],
        )
        self.assertEqual(
            [edge["target_public_key"] for edge in outgoing_relationships(
                graph, REPEATER_A
            )],
            [REPEATER_B],
        )
        self.assertEqual(
            [edge["source_public_key"] for edge in incoming_relationships(
                graph, REPEATER_B
            )],
            [REPEATER_A],
        )
        self.assertEqual(
            nodes_with_inferred_connections(graph),
            sorted((REPEATER_A, REPEATER_B, REPEATER_C)),
        )
        self.assertEqual(
            weakly_connected_components(graph)[0]["public_keys"],
            sorted((REPEATER_A, REPEATER_B, REPEATER_C)),
        )
        provenance = graph["directed_edges"][0]["provenance"][0]
        self.assertEqual(provenance["observation_id"], 1)
        self.assertEqual(provenance["session_id"], "survey-a")
        self.assertEqual(provenance["timestamp"], "2026-01-02T03:04:05Z")
        self.assertEqual(provenance["source_hash_width_bytes"], 3)
        self.assertEqual(provenance["target_hash_width_bytes"], 3)
        self.assertEqual(provenance["source_hop_index"], 0)
        self.assertEqual(provenance["target_hop_index"], 1)

    def test_multiple_observations_aggregate_without_transmission_claims(self):
        payload = route_packet([REPEATER_A[:6], REPEATER_B[:6]])
        graph = make_graph(
            [
                observation(payload, id=1, session_id="survey-a", ts="t1"),
                observation(payload, id=2, session_id="survey-b", ts="t2"),
            ],
            [{"public_key": REPEATER_A}, {"public_key": REPEATER_B}],
        )
        edge = graph["directed_edges"][0]

        self.assertEqual(edge["evidence_observation_count"], 2)
        self.assertEqual(edge["adjacency_occurrence_count"], 2)
        self.assertEqual(edge["distinct_session_count"], 2)
        self.assertEqual(
            edge["evidence_counts_by_session"],
            [
                {"session_id": "survey-a", "route_observation_count": 1},
                {"session_id": "survey-b", "route_observation_count": 1},
            ],
        )
        self.assertIsNone(edge["independent_transmission_count"])
        self.assertFalse(edge["independent_transmission_count_available"])
        self.assertEqual(len(edge["provenance"]), 2)
        self.assertEqual(
            evidence_counts_by_session(graph),
            [
                {
                    "session_id": "survey-a",
                    "edge_support_observation_count": 1,
                    "adjacency_occurrence_count": 1,
                },
                {
                    "session_id": "survey-b",
                    "edge_support_observation_count": 1,
                    "adjacency_occurrence_count": 1,
                },
            ],
        )

    def test_duplicate_observations_keep_duplicate_ids_but_count_once(self):
        payload = route_packet([REPEATER_A[:6], REPEATER_B[:6]])
        graph = make_graph(
            [observation(payload, id=1), observation(payload, id=2)],
            [{"public_key": REPEATER_A}, {"public_key": REPEATER_B}],
        )
        edge = graph["directed_edges"][0]

        self.assertEqual(edge["evidence_observation_count"], 1)
        self.assertEqual(edge["provenance"][0]["observation_id"], 1)
        self.assertEqual(edge["provenance"][0]["duplicate_observation_ids"], [2])
        self.assertEqual(
            graph["diagnostics"]["input_observation_count"],
            2,
        )

    def test_ambiguous_and_unknown_middle_hops_remain_unresolved_without_bridging(self):
        ambiguous_route = route_packet(
            [REPEATER_A[:2], "82", REPEATER_C[:2]], width=1
        )
        unknown_route = route_packet(
            [REPEATER_A[:6], "aabbcc", REPEATER_C[:6]], width=3
        )
        graph = make_graph(
            [
                observation(ambiguous_route, id=1, ts="ambiguous"),
                observation(unknown_route, id=2, ts="unknown"),
            ],
            [
                {"public_key": REPEATER_A},
                {"public_key": REPEATER_C},
                {"public_key": ETA1_BASE},
                {"public_key": OTHER_82},
            ],
        )

        self.assertEqual(graph["directed_edges"], [])
        self.assertEqual(graph["diagnostics"]["unresolved_hop_count"], 2)
        self.assertEqual(graph["diagnostics"]["unresolved_adjacency_count"], 4)
        self.assertEqual(
            unresolved_adjacency_counts(graph)["by_reason"],
            [
                {
                    "reason": "ambiguous_hash_prevents_adjacency_resolution",
                    "count": 2,
                },
                {
                    "reason": "unknown_hash_prevents_adjacency_resolution",
                    "count": 2,
                },
            ],
        )
        ambiguous_hop = next(
            item for item in graph["unresolved_hops"]
            if item["identity_status"] == "ambiguous"
        )
        self.assertEqual(
            ambiguous_hop["candidate_repeater_keys"],
            sorted((ETA1_BASE, OTHER_82)),
        )

    def test_disconnected_components_and_cycles_are_deterministic(self):
        routes = [
            [REPEATER_A, REPEATER_B],
            [REPEATER_B, REPEATER_A],
            [REPEATER_C, REPEATER_D],
            [REPEATER_D, REPEATER_C],
        ]
        rows = [
            observation(
                route_packet([source[:6], target[:6]]),
                id=index,
                ts=f"t{index}",
            )
            for index, (source, target) in enumerate(routes, 1)
        ]
        repeaters = [
            {"public_key": key}
            for key in (REPEATER_A, REPEATER_B, REPEATER_C, REPEATER_D)
        ]
        graph = make_graph(rows, repeaters)
        reversed_graph = make_graph(list(reversed(rows)), list(reversed(repeaters)))

        components = weakly_connected_components(graph)
        self.assertEqual(
            [item["public_keys"] for item in components],
            [
                sorted((REPEATER_A, REPEATER_B)),
                sorted((REPEATER_C, REPEATER_D)),
            ],
        )
        self.assertEqual(graph, reversed_graph)
        self.assertEqual(
            {edge["source_public_key"] for edge in graph["directed_edges"]},
            {REPEATER_A, REPEATER_B, REPEATER_C, REPEATER_D},
        )

    def test_singleton_hash_does_not_create_receiver_or_fabricated_edges(self):
        graph = make_graph(
            [observation(route_packet([REPEATER_A[:6]]))],
            [{"public_key": REPEATER_A}],
        )

        self.assertEqual(graph["directed_edges"], [])
        self.assertEqual(nodes_with_inferred_connections(graph), [])
        self.assertEqual(weakly_connected_components(graph), [])
        self.assertEqual(graph["nodes"][0]["connectivity_status"], "unknown")
        self.assertEqual(graph["diagnostics"]["unknown_connectivity_node_count"], 1)

    def test_graph_never_claims_verified_connectivity_or_rf_probability(self):
        graph = make_graph(
            [observation(route_packet([REPEATER_A[:6], REPEATER_B[:6]]))],
            [{"public_key": REPEATER_A}, {"public_key": REPEATER_B}],
        )

        self.assertFalse(graph["radio_connectivity_verified"])
        self.assertFalse(graph["independent_transmission_count_available"])
        edge = graph["directed_edges"][0]
        self.assertEqual(edge["connectivity_status"], "inferred_not_verified")
        self.assertNotIn("probability", edge)
        self.assertFalse(
            graph["evidence_types"]["observed_neighbour_relationship"]["available"]
        )
        self.assertFalse(
            graph["evidence_types"]["predicted_rf_relationship"]["available"]
        )

    def test_rejects_fabricated_candidate_that_does_not_match_route_hash(self):
        evidence = extract_connectivity_evidence(
            [observation(route_packet([REPEATER_A[:6], REPEATER_B[:6]]))],
            [{"public_key": REPEATER_A}, {"public_key": REPEATER_B}],
        )
        evidence["routes"][0]["hops"][0]["candidate_repeater_keys"] = [
            REPEATER_C
        ]

        with self.assertRaisesRegex(ValueError, "does not match route hash"):
            build_connectivity_graph(evidence)

    def test_provenance_and_input_graph_limits_are_enforced(self):
        one = route_packet([REPEATER_A[:6], REPEATER_B[:6]])
        two = route_packet([
            REPEATER_A[:6], REPEATER_B[:6], REPEATER_C[:6]
        ])
        evidence = extract_connectivity_evidence(
            [observation(one)],
            [{"public_key": REPEATER_A}, {"public_key": REPEATER_B}],
        )
        with mock.patch("network.connectivity_graph.MAX_GRAPH_OBSERVATIONS", 0):
            with self.assertRaisesRegex(ValueError, "observations exceed"):
                build_connectivity_graph(evidence)

        with mock.patch("network.connectivity_graph.MAX_GRAPH_ROUTES", 0):
            with self.assertRaisesRegex(ValueError, "routes exceed"):
                build_connectivity_graph(evidence)

        with mock.patch("network.connectivity_graph.MAX_GRAPH_PROVENANCE_RECORDS", 1):
            with self.assertRaisesRegex(ValueError, "provenance exceeds"):
                build_connectivity_graph(extract_connectivity_evidence(
                    [observation(two)],
                    [
                        {"public_key": REPEATER_A},
                        {"public_key": REPEATER_B},
                        {"public_key": REPEATER_C},
                    ],
                ))

        with mock.patch("network.connectivity_graph.MAX_GRAPH_EDGES", 1):
            with self.assertRaisesRegex(ValueError, "graph edges exceed"):
                build_connectivity_graph(extract_connectivity_evidence(
                    [observation(two)],
                    [
                        {"public_key": REPEATER_A},
                        {"public_key": REPEATER_B},
                        {"public_key": REPEATER_C},
                    ],
                ))

        with mock.patch("network.connectivity_graph.MAX_GRAPH_OUTPUT_RECORDS", 1):
            with self.assertRaisesRegex(ValueError, "graph output exceeds"):
                build_connectivity_graph(evidence)

    def test_candidate_only_nodes_are_unknown_and_not_components(self):
        payload = route_packet([REPEATER_A[:2], "82"], width=1)
        graph = make_graph(
            [observation(payload)],
            [
                {"public_key": REPEATER_A},
                {"public_key": ETA1_BASE},
                {"public_key": OTHER_82},
            ],
        )

        self.assertEqual(graph["directed_edges"], [])
        self.assertEqual(
            [node["connectivity_status"] for node in graph["nodes"]],
            ["unknown", "unknown", "unknown"],
        )
        self.assertEqual(weakly_connected_components(graph), [])


if __name__ == "__main__":
    unittest.main()
