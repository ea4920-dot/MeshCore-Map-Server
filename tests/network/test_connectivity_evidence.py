import copy
import unittest
from unittest import mock

from network.connectivity_evidence import extract_connectivity_evidence
from wardriving.coverage_analysis import prepare_repeater_index


REPEATER_A = "112233" + "aa" * 29
REPEATER_B = "445566" + "bb" * 29
REPEATER_C = "778899" + "cc" * 29
ETA1_BASE = "828f55" + "11" * 29
OTHER_82 = "82" + "22" * 31


def route_packet(hops, width, route_type=1, payload=b"\x00"):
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


class ConnectivityEvidenceTests(unittest.TestCase):
    def test_emits_only_unique_consecutive_directed_repeater_adjacencies(self):
        payload = route_packet(
            [REPEATER_A[:6], REPEATER_B[:6], REPEATER_C[:6]], 3, route_type=0
        )
        result = extract_connectivity_evidence(
            [observation(payload)],
            [
                {"public_key": REPEATER_C},
                {"public_key": REPEATER_A},
                {"public_key": REPEATER_B},
            ],
        )

        self.assertEqual(len(result["routes"]), 1)
        self.assertEqual(
            [hop["hash"] for hop in result["routes"][0]["hops"]],
            [REPEATER_A[:6], REPEATER_B[:6], REPEATER_C[:6]],
        )
        self.assertTrue(all(
            hop["hash_width_bytes"] == 3
            for hop in result["routes"][0]["hops"]
        ))
        self.assertEqual(
            [
                (edge["source_public_key"], edge["target_public_key"])
                for edge in result["adjacencies"]
            ],
            [(REPEATER_A, REPEATER_B), (REPEATER_B, REPEATER_C)],
        )
        first_provenance = result["adjacencies"][0]["provenance"][0]
        self.assertEqual(first_provenance["observation_id"], 1)
        self.assertEqual(first_provenance["session_id"], "survey-a")
        self.assertEqual(first_provenance["timestamp"], "2026-01-02T03:04:05Z")
        self.assertEqual(first_provenance["source_hop_index"], 0)
        self.assertEqual(first_provenance["target_hop_index"], 1)
        self.assertEqual(first_provenance["source_candidate_count"], 1)
        self.assertEqual(first_provenance["target_candidate_count"], 1)
        self.assertEqual(result["adjacencies"][0]["evidence_type"],
                         "inferred_route_adjacency_not_verified_connectivity")

    def test_ambiguous_one_byte_hash_preserves_candidates_without_edge(self):
        payload = route_packet(["82", REPEATER_B[:2]], 1)
        result = extract_connectivity_evidence(
            [observation(payload)],
            [
                {"public_key": ETA1_BASE},
                {"public_key": OTHER_82},
                {"public_key": REPEATER_B},
            ],
        )
        hops = result["routes"][0]["hops"]

        self.assertEqual(hops[0]["identity_status"], "ambiguous")
        self.assertEqual(
            hops[0]["candidate_repeater_keys"],
            sorted((ETA1_BASE, OTHER_82)),
        )
        self.assertEqual(hops[0]["hash_width_bytes"], 1)
        self.assertEqual(hops[0]["candidate_count"], 2)
        self.assertEqual(result["adjacencies"], [])
        self.assertEqual(result["diagnostics"]["ambiguous_hop_count"], 1)

    def test_preserves_two_byte_hash_width(self):
        payload = route_packet([REPEATER_A[:4], REPEATER_B[:4]], 2)
        result = extract_connectivity_evidence(
            [observation(payload)],
            [{"public_key": REPEATER_A}, {"public_key": REPEATER_B}],
        )

        self.assertEqual(
            [hop["hash_width_bytes"] for hop in result["routes"][0]["hops"]],
            [2, 2],
        )
        self.assertEqual(len(result["adjacencies"]), 1)

    def test_unknown_hash_is_preserved_and_breaks_adjacency(self):
        payload = route_packet(
            [REPEATER_A[:6], "aabbcc", REPEATER_B[:6]], 3
        )
        result = extract_connectivity_evidence(
            [observation(payload)],
            [
                {"public_key": REPEATER_A},
                {"public_key": REPEATER_B},
            ],
        )
        hops = result["routes"][0]["hops"]

        self.assertEqual(hops[1]["identity_status"], "unknown")
        self.assertEqual(hops[1]["candidate_count"], 0)
        self.assertEqual(hops[1]["candidate_repeater_keys"], [])
        self.assertEqual(result["adjacencies"], [])
        self.assertEqual(result["diagnostics"]["unknown_hop_count"], 1)

    def test_ambiguous_middle_hop_does_not_bridge_unique_endpoints(self):
        payload = route_packet(
            [REPEATER_A[:2], "82", REPEATER_C[:2]], 1
        )
        result = extract_connectivity_evidence(
            [observation(payload)],
            [
                {"public_key": REPEATER_A},
                {"public_key": REPEATER_C},
                {"public_key": ETA1_BASE},
                {"public_key": OTHER_82},
            ],
        )

        self.assertEqual(result["routes"][0]["hops"][1]["identity_status"],
                         "ambiguous")
        self.assertEqual(result["adjacencies"], [])

    def test_unsupported_direct_routes_are_not_used_as_edges(self):
        rows = [
            observation(route_packet(
                [REPEATER_A[:6], REPEATER_B[:6]], 3, route_type=route_type
            ), id=route_type)
            for route_type in (2, 3)
        ]
        result = extract_connectivity_evidence(
            rows,
            [{"public_key": REPEATER_A}, {"public_key": REPEATER_B}],
        )

        self.assertEqual(result["routes"], [])
        self.assertEqual(result["adjacencies"], [])
        self.assertEqual(result["diagnostics"]["unsupported_route_type_count"], 2)

    def test_malformed_packets_are_counted_and_not_returned(self):
        result = extract_connectivity_evidence(
            [
                observation("not-hex"),
                observation(route_packet([REPEATER_A[:6]], 3)[:-2]),
            ],
            [{"public_key": REPEATER_A}],
        )

        self.assertEqual(result["routes"], [])
        self.assertEqual(result["adjacencies"], [])
        self.assertEqual(result["diagnostics"]["malformed_route_count"], 2)

    def test_exact_duplicate_observations_are_grouped_not_counted_as_transmissions(self):
        payload = route_packet([REPEATER_A[:6], REPEATER_B[:6]], 3)
        rows = [
            observation(payload, id=1),
            observation(payload, id=2),
        ]
        result = extract_connectivity_evidence(
            rows,
            [{"public_key": REPEATER_A}, {"public_key": REPEATER_B}],
        )
        edge = result["adjacencies"][0]

        self.assertEqual(result["diagnostics"]["duplicate_observation_count"], 1)
        self.assertEqual(edge["observation_count"], 1)
        self.assertEqual(edge["provenance"][0]["observation_id"], 1)
        self.assertEqual(edge["provenance"][0]["duplicate_observation_ids"], [2])
        self.assertIsNone(edge["independent_transmission_count"])
        self.assertFalse(edge["independent_transmission_count_available"])
        self.assertNotIn("payload_hex", result)

    def test_output_is_deterministic_and_does_not_mutate_inputs(self):
        payload = route_packet([REPEATER_A[:6], REPEATER_B[:6]], 3)
        rows = [observation(payload)]
        repeaters = [
            {"public_key": REPEATER_B, "name": "B"},
            {"public_key": REPEATER_A, "name": "A"},
        ]
        original_rows = copy.deepcopy(rows)
        original_repeaters = copy.deepcopy(repeaters)
        prepared = prepare_repeater_index(repeaters)

        first = extract_connectivity_evidence(rows, prepared)
        second = extract_connectivity_evidence(rows, prepared)

        self.assertEqual(first, second)
        self.assertEqual(rows, original_rows)
        self.assertEqual(repeaters, original_repeaters)

    def test_receiver_is_never_added_as_a_graph_endpoint(self):
        payload = route_packet([REPEATER_A[:6], REPEATER_B[:6]], 3)
        result = extract_connectivity_evidence(
            [observation(payload)],
            [{"public_key": REPEATER_A}, {"public_key": REPEATER_B}],
        )

        self.assertFalse(result["receiver_to_repeater_edges_inferred"])
        self.assertTrue(all(
            "receiver" not in edge["source_public_key"]
            and "receiver" not in edge["target_public_key"]
            for edge in result["adjacencies"]
        ))
        self.assertEqual(len(result["adjacencies"]), 1)

    def test_observation_hop_and_candidate_expansion_limits_are_enforced(self):
        payload = route_packet(
            [REPEATER_A[:6], REPEATER_B[:6]], 3
        )
        repeaters = [{"public_key": REPEATER_A}, {"public_key": REPEATER_B}]
        with mock.patch("network.connectivity_evidence.MAX_CONNECTIVITY_OBSERVATIONS", 1):
            with self.assertRaisesRegex(ValueError, "observations exceeds"):
                extract_connectivity_evidence(
                    [observation(payload), observation(payload, id=2)],
                    repeaters,
                )

        with mock.patch("network.connectivity_evidence.MAX_CONNECTIVITY_ROUTE_HOPS", 1):
            with self.assertRaisesRegex(ValueError, "route-hop limit"):
                extract_connectivity_evidence([observation(payload)], repeaters)

        ambiguous_payload = route_packet(["82"], 1)
        with mock.patch(
            "network.connectivity_evidence.MAX_CONNECTIVITY_CANDIDATE_REFERENCES", 1
        ):
            with self.assertRaisesRegex(ValueError, "candidate identities"):
                extract_connectivity_evidence(
                    [observation(ambiguous_payload)],
                    [{"public_key": ETA1_BASE}, {"public_key": OTHER_82}],
                )

    def test_non_packet_rows_are_skipped(self):
        result = extract_connectivity_evidence(
            [observation(route_packet([REPEATER_A[:6]], 3), kind="track")],
            [{"public_key": REPEATER_A}],
        )

        self.assertEqual(result["routes"], [])
        self.assertEqual(result["diagnostics"]["non_packet_observation_count"], 1)


if __name__ == "__main__":
    unittest.main()
