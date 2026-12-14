import unittest

from network.connectivity_evidence import extract_connectivity_evidence
from network.connectivity_graph import (
    build_connectivity_graph,
    nodes_with_inferred_connections,
    weakly_connected_components,
)
from connectivity_network_fixtures import (
    SMALL_A,
    SMALL_B,
    SMALL_C,
    SMALL_ETA1,
    SMALL_OTHER_82,
    large_network,
    large_network_observations,
    regional_network,
    small_network,
)


def build(repeaters, observations):
    evidence = extract_connectivity_evidence(observations, repeaters)
    return evidence, build_connectivity_graph(evidence)


class ConnectivityNetworkValidationTests(unittest.TestCase):
    def test_five_repeater_network_preserves_widths_gaps_and_components(self):
        repeaters, observations = small_network()
        evidence, graph = build(repeaters, observations)

        self.assertEqual(len(repeaters), 5)
        self.assertTrue(any(
            repeater["lat"] is None or repeater["lon"] is None
            for repeater in repeaters
        ))
        self.assertEqual(evidence["diagnostics"]["duplicate_observation_count"], 1)
        self.assertEqual(
            {
                (route["hash_width_bytes"], hop["identity_status"])
                for route in evidence["routes"]
                for hop in route["hops"]
            },
            {
                (1, "unique_match"),
                (1, "ambiguous"),
                (2, "unique_match"),
                (3, "unique_match"),
                (3, "unknown"),
            },
        )
        self.assertEqual(len(graph["directed_edges"]), 3)
        self.assertEqual(
            [
                component["public_keys"]
                for component in weakly_connected_components(graph)
            ],
            [
                sorted((SMALL_A, SMALL_B, SMALL_C)),
                sorted((SMALL_ETA1, SMALL_OTHER_82)),
            ],
        )
        self.assertEqual(graph["diagnostics"]["unresolved_hop_count"], 2)
        self.assertEqual(graph["diagnostics"]["unresolved_adjacency_count"], 4)
        self.assertFalse(graph["radio_connectivity_verified"])

    def test_dense_repeats_do_not_claim_independent_transmissions(self):
        sparse_repeaters, sparse_rows = small_network(dense_repeats=1)
        dense_repeaters, dense_rows = small_network(dense_repeats=8)
        sparse_evidence, sparse_graph = build(sparse_repeaters, sparse_rows)
        dense_evidence, dense_graph = build(dense_repeaters, dense_rows)

        def edge_ab(graph):
            return next(
                edge for edge in graph["directed_edges"]
                if edge["source_public_key"] == SMALL_A
                and edge["target_public_key"] == SMALL_B
            )

        sparse_edge = edge_ab(sparse_graph)
        dense_edge = edge_ab(dense_graph)
        self.assertEqual(sparse_edge["evidence_observation_count"], 2)
        self.assertEqual(dense_edge["evidence_observation_count"], 9)
        self.assertEqual(dense_edge["evidence_observation_count"] - 1, 8)
        self.assertIsNone(dense_edge["independent_transmission_count"])
        self.assertFalse(dense_graph["independent_transmission_count_available"])
        self.assertEqual(sparse_evidence["diagnostics"]["duplicate_observation_count"], 1)
        self.assertEqual(dense_evidence["diagnostics"]["duplicate_observation_count"], 1)

    def test_one_hundred_repeater_regional_network_is_sparse_and_disconnected(self):
        repeaters, observations = regional_network()
        evidence, graph = build(repeaters, observations)

        self.assertEqual(len(repeaters), 100)
        self.assertTrue(all(
            route["hash_width_bytes"] == 2
            for route in evidence["routes"]
        ))
        self.assertEqual(len(graph["directed_edges"]), 98)
        self.assertEqual(
            [len(component["public_keys"])
             for component in weakly_connected_components(graph)],
            [50, 50],
        )
        self.assertEqual(len(nodes_with_inferred_connections(graph)), 100)

    def test_four_thousand_repeater_network_has_bounded_sparse_chain(self):
        repeaters, observations = large_network()
        evidence, graph = build(repeaters, observations)

        self.assertEqual(len(repeaters), 4000)
        self.assertTrue(all(
            route["hash_width_bytes"] == 3
            for route in evidence["routes"]
        ))
        self.assertLessEqual(
            max(len(route["hops"]) for route in evidence["routes"]),
            21,
        )
        self.assertEqual(len(graph["directed_edges"]), 3999)
        self.assertEqual(len(nodes_with_inferred_connections(graph)), 4000)
        self.assertEqual(
            [len(component["public_keys"])
             for component in weakly_connected_components(graph)],
            [4000],
        )

    def test_empty_observations_and_missing_directory_are_normal(self):
        empty_evidence, empty_graph = build([], [])
        self.assertEqual(empty_evidence["diagnostics"]["observations_scanned"], 0)
        self.assertEqual(empty_graph["nodes"], [])
        self.assertEqual(empty_graph["directed_edges"], [])
        self.assertEqual(weakly_connected_components(empty_graph), [])

        repeaters, rows = small_network()
        missing_directory_evidence, missing_directory_graph = build([], [rows[0]])
        self.assertEqual(len(missing_directory_evidence["routes"]), 1)
        self.assertEqual(missing_directory_graph["directed_edges"], [])
        self.assertEqual(
            missing_directory_graph["diagnostics"]["unresolved_hop_count"],
            3,
        )

        no_observations_evidence, no_observations_graph = build(repeaters, [])
        self.assertEqual(no_observations_evidence["routes"], [])
        self.assertEqual(no_observations_graph["nodes"], [])
        self.assertEqual(no_observations_graph["directed_edges"], [])

    def test_results_are_invariant_to_nonsemantic_directory_and_row_order(self):
        repeaters, observations = small_network(dense_repeats=4)
        first_evidence = extract_connectivity_evidence(observations, repeaters)
        reversed_evidence = extract_connectivity_evidence(
            list(reversed(observations)),
            list(reversed(repeaters)),
        )
        first = build_connectivity_graph(first_evidence)
        reordered = build_connectivity_graph(reversed_evidence)

        self.assertEqual(first_evidence, reversed_evidence)
        self.assertEqual(first, reordered)

    def test_ten_thousand_large_network_observations_remain_within_limits(self):
        repeaters, _ = large_network()
        observations = large_network_observations(repeaters, 10_000)
        evidence, graph = build(repeaters, observations)

        self.assertEqual(evidence["diagnostics"]["observations_scanned"], 10_000)
        self.assertEqual(evidence["diagnostics"]["decoded_route_hop_count"], 20_000)
        self.assertEqual(len(graph["directed_edges"]), 3999)
        self.assertTrue(all(
            edge["independent_transmission_count"] is None
            for edge in graph["directed_edges"]
        ))


if __name__ == "__main__":
    unittest.main()
