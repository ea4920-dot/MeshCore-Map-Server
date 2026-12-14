import copy
import math
import unittest
from unittest import mock

from wardriving.protocol import decode_route
from wardriving.coverage_analysis import (
    MATCH_AMBIGUOUS,
    MATCH_UNKNOWN,
    MATCH_UNIQUE,
    aggregate_receptions,
    calculate_snr_margin,
    analyze_coverage,
    analyze_reception_route,
    distance_to_candidate_repeaters,
    extract_route_candidates,
    geographical_distance_m,
    prepare_repeater_index,
)


ETA1_BASE_KEY = "828f55" + "11" * 29
OTHER_82_KEY = "82" + "22" * 31


def route_payload(hops, width, route_type=0):
    header = bytes([route_type]) + (b"\x00" * 4 if route_type in (0, 3) else b"")
    encoded = ((width - 1) << 6) | len(hops)
    return (
        header
        + bytes([encoded])
        + b"".join(bytes.fromhex(hop) for hop in hops)
        + b"\x00"
    ).hex()


class CoverageAnalysisTests(unittest.TestCase):
    def test_extracts_eta1_base_final_hash_candidate(self):
        repeaters = [{"public_key": ETA1_BASE_KEY}]
        result = extract_route_candidates(route_payload(["828f55"], 3), repeaters)

        self.assertEqual(result["identity"]["status"], MATCH_UNIQUE)
        self.assertEqual(
            result["identity"]["final_candidate"]["candidate_repeater_keys"],
            [ETA1_BASE_KEY],
        )
        self.assertEqual(result["identity"]["intermediate_candidates"], [])

    def test_preserves_ambiguous_one_byte_hash_without_nearest_assignment(self):
        repeaters = [
            {"public_key": ETA1_BASE_KEY, "lat": 51.5000, "lon": -1.0000},
            {"public_key": OTHER_82_KEY, "lat": 51.6000, "lon": -1.0000},
        ]
        result = extract_route_candidates(route_payload(["82"], 1), repeaters)
        final = result["identity"]["final_candidate"]

        self.assertEqual(result["identity"]["status"], MATCH_AMBIGUOUS)
        self.assertEqual(
            final["candidate_repeater_keys"],
            sorted([ETA1_BASE_KEY, OTHER_82_KEY]),
        )
        distances = distance_to_candidate_repeaters(
            {"lat": 51.5010, "lon": -1.0000},
            final["candidate_repeater_keys"],
            repeaters,
        )
        self.assertEqual(len(distances), 2)
        distances_by_key = {item["public_key"]: item["distance_m"] for item in distances}
        self.assertLess(
            distances_by_key[ETA1_BASE_KEY],
            distances_by_key[OTHER_82_KEY],
        )
        self.assertNotIn("repeater_key", final)

    def test_route_analysis_includes_each_ambiguous_candidates_distance(self):
        repeaters = [
            {"public_key": ETA1_BASE_KEY, "lat": 51.5, "lon": -1.0},
            {"public_key": OTHER_82_KEY, "lat": 52.0, "lon": -1.0},
        ]
        result = analyze_reception_route(
            route_payload(["82"], 1),
            {"lat": 51.501, "lon": -1.0},
            repeaters,
        )
        final = result["identity"]["final_candidate"]

        self.assertEqual(final["status"], MATCH_AMBIGUOUS)
        self.assertEqual(len(final["candidate_distances"]), 2)
        distances_by_key = {
            entry["public_key"]: entry["distance_m"]
            for entry in final["candidate_distances"]
        }
        self.assertLess(
            distances_by_key[ETA1_BASE_KEY],
            distances_by_key[OTHER_82_KEY],
        )
        self.assertNotIn("repeater_key", final)

    def test_extracts_intermediate_candidates_and_classifies_each_hop(self):
        repeater_a = "112233" + "aa" * 29
        repeater_b = "445566" + "bb" * 29
        repeaters = [
            {"public_key": repeater_a},
            {"public_key": repeater_b},
            {"public_key": ETA1_BASE_KEY},
        ]

        result = extract_route_candidates(
            route_payload(["112233", "445566", "828f55"], 3), repeaters
        )

        identity = result["identity"]
        self.assertEqual(identity["status"], MATCH_UNIQUE)
        self.assertEqual(
            [hop["status"] for hop in identity["intermediate_candidates"]],
            [MATCH_UNIQUE, MATCH_UNIQUE],
        )
        self.assertEqual(
            [hop["candidate_repeater_keys"][0] for hop in identity["intermediate_candidates"]],
            [repeater_a, repeater_b],
        )
        self.assertEqual(identity["final_candidate"]["hop_index"], 2)

    def test_prepared_and_uncached_indexes_produce_identical_results(self):
        repeaters = [
            {"public_key": ETA1_BASE_KEY},
            {"public_key": OTHER_82_KEY},
            {"public_key": "445566" + "bb" * 29},
        ]
        prepared = prepare_repeater_index(repeaters)
        payloads = [
            route_payload(["82"], 1),
            route_payload(["828f"], 2),
            route_payload(["828f55"], 3),
            route_payload(["828f55", "445566"], 3),
        ]

        for payload in payloads:
            with self.subTest(payload=payload):
                self.assertEqual(
                    extract_route_candidates(payload, repeaters),
                    extract_route_candidates(payload, prepared),
                )

    def test_candidate_expansion_is_bounded_without_truncating_identities(self):
        repeaters = [
            {"public_key": "aa" + f"{number:04x}" + "00" * 29}
            for number in range(1600)
        ]
        payload = route_payload(["aa"] * 63, 1)

        with self.assertRaisesRegex(ValueError, "candidate identities"):
            extract_route_candidates(payload, repeaters)

    def test_distance_limit_applies_to_only_selected_compatible_hops(self):
        selected = "a1b2c3" + "11" * 29
        unrelated = "a1b2dd" + "22" * 29
        observation = {
            "id": 1,
            "kind": "packet",
            "lat": 37.5,
            "lon": -122.2,
            "rssi": -90,
            "snr": 5,
            "payload_hex": route_payload(["a1b2c3", "a1b2c3"], 3),
        }

        with mock.patch(
            "wardriving.coverage_analysis.MAX_CANDIDATE_DISTANCE_RESULTS", 1
        ), self.assertRaisesRegex(ValueError, "selected repeater distances"):
            analyze_coverage(
                [observation],
                [
                    {"public_key": selected, "lat": 37.5, "lon": -122.2},
                    {"public_key": unrelated, "lat": -33.8, "lon": 151.2},
                ],
                repeater_key=selected,
            )

    def test_two_byte_eta1_prefix_is_a_unique_match(self):
        result = extract_route_candidates(
            route_payload(["828f"], 2),
            [{"public_key": ETA1_BASE_KEY}, {"public_key": OTHER_82_KEY}],
        )
        self.assertEqual(result["identity"]["status"], MATCH_UNIQUE)
        self.assertEqual(
            result["identity"]["final_candidate"]["candidate_repeater_keys"],
            [ETA1_BASE_KEY],
        )

    def test_invalid_or_unsupported_routes_are_unknown(self):
        repeaters = [{"public_key": ETA1_BASE_KEY}]

        for payload in ("not hex", "00", route_payload(["828f55"], 3, route_type=2)):
            with self.subTest(payload=payload):
                result = extract_route_candidates(payload, repeaters)
                self.assertEqual(result["identity"]["status"], MATCH_UNKNOWN)

    def test_geographical_distance_and_invalid_coordinates(self):
        distance = geographical_distance_m(0, 0, 0, 1)
        self.assertAlmostEqual(distance, 111_195, delta=100)
        self.assertAlmostEqual(
            geographical_distance_m(0, 179.9, 0, -179.9),
            22_239,
            delta=100,
        )
        self.assertIsNone(geographical_distance_m(91, 0, 0, 0))

    def test_candidate_distances_retain_missing_coordinate_candidates(self):
        known_key = "11" * 32
        missing_key = "22" * 32
        distances = distance_to_candidate_repeaters(
            {"lat": 51.5, "lon": -1.5},
            [known_key, missing_key],
            [
                {"public_key": known_key, "lat": 51.5, "lon": -1.5},
                {"public_key": missing_key, "lat": None, "lon": -1.5},
            ],
        )
        self.assertEqual(
            distances,
            [
                {"public_key": known_key, "distance_m": 0.0},
                {"public_key": missing_key, "distance_m": None},
            ],
        )
        result = analyze_reception_route(
            route_payload(["111111"], 3),
            {"lat": 51.5, "lon": -1.5},
            [{"public_key": known_key, "lat": None, "lon": -1.5}],
        )
        self.assertIsNone(
            result["identity"]["final_candidate"]["candidate_distances"][0]["distance_m"]
        )

    def test_snr_margin_requires_explicit_threshold_and_rejects_invalid_values(self):
        self.assertEqual(calculate_snr_margin(7.5, 3), 4.5)
        self.assertEqual(calculate_snr_margin(-8, -10), 2)
        self.assertIsNone(calculate_snr_margin(None, 3))
        self.assertIsNone(calculate_snr_margin(float("nan"), 3))
        self.assertIsNone(calculate_snr_margin(1e308, -1e308))
        with self.assertRaises(ValueError):
            calculate_snr_margin(5, float("inf"))

    def test_aggregation_uses_medians_sessions_and_deduplicates_without_mutation(self):
        observations = [
            {
                "kind": "packet", "lat": 51.5, "lon": -1.5, "rssi": -80,
                "snr": 4, "session_id": "session-a", "ts": "one",
                "payload_hex": "01aa",
            },
            {
                "kind": "packet", "lat": 51.5001, "lon": -1.5001, "rssi": -100,
                "snr": 8, "session_id": "session-b", "ts": "two",
                "payload_hex": "01bb",
            },
            {
                "kind": "packet", "lat": 51.5, "lon": -1.5, "rssi": -80,
                "snr": 4, "session_id": "session-a", "ts": "one",
                "payload_hex": "01aa",
            },
            {
                "kind": "packet", "lat": 51.5, "lon": -1.5, "rssi": -80,
                "snr": float("nan"), "session_id": "session-c", "ts": "three",
            },
            {"kind": "packet", "lat": 91, "lon": 0, "rssi": -90, "snr": 2},
            {"kind": "packet", "lat": 51.5, "lon": -1.5, "rssi": "bad", "snr": 2},
            {"kind": "track", "lat": 51.5, "lon": -1.5, "rssi": -90, "snr": 2},
            None,
        ]
        original = copy.deepcopy(observations)

        result = aggregate_receptions(
            observations, cell_size_m=100, required_snr_db=2
        )

        self.assertEqual(observations, original)
        self.assertEqual(len(result["cells"]), 1)
        quality = result["cells"][0]["quality"]
        self.assertEqual(quality["median_rssi_dbm"], -80)
        self.assertEqual(quality["median_snr_db"], 6)
        self.assertEqual(quality["snr_10th_percentile_db"], 4.4)
        self.assertEqual(quality["median_snr_margin_db"], 4)
        self.assertEqual(quality["observation_count"], 3)
        self.assertEqual(quality["snr_observation_count"], 2)
        self.assertEqual(quality["session_count"], 3)
        self.assertFalse(quality["independent_reception_count_available"])
        self.assertIsNone(quality["independent_reception_count"])
        self.assertGreater(quality["reception_density_per_km2"], 0)
        self.assertEqual(result["diagnostics"]["duplicates"], 1)
        self.assertEqual(result["diagnostics"]["invalid_snr"], 1)
        self.assertEqual(result["diagnostics"]["invalid_coordinates"], 1)
        self.assertEqual(result["diagnostics"]["invalid_rssi"], 1)
        self.assertEqual(result["diagnostics"]["non_packet"], 1)
        self.assertEqual(result["diagnostics"]["invalid_observation"], 1)
        self.assertNotIn("identity", result["cells"][0])

    def test_aggregation_without_threshold_does_not_infer_snr_margin(self):
        result = aggregate_receptions([
            {"lat": 51.5, "lon": -1.5, "rssi": -90, "snr": 6},
        ])
        quality = result["cells"][0]["quality"]
        self.assertEqual(quality["median_snr_db"], 6)
        self.assertNotIn("median_snr_margin_db", quality)

    def test_aggregation_rejects_unbounded_parameters(self):
        with self.assertRaises(ValueError):
            aggregate_receptions([], cell_size_m=0)

    def test_attribution_counts_final_hash_widths_separately_from_intermediate(self):
        repeaters = [
            {"public_key": ETA1_BASE_KEY, "name": "ETA1 Base"},
            {"public_key": OTHER_82_KEY, "name": "Other 82 repeater"},
        ]
        rows = [
            {
                "id": 1, "kind": "packet", "session_id": "s1",
                "lat": 51.5, "lon": -1.5, "rssi": -90, "snr": 4,
                "payload_hex": route_payload(["82"], 1),
            },
            {
                "id": 2, "kind": "packet", "session_id": "s1",
                "lat": 51.5, "lon": -1.5, "rssi": -91, "snr": 5,
                "payload_hex": route_payload(["828f"], 2),
            },
            {
                "id": 3, "kind": "packet", "session_id": "s2",
                "lat": 51.5, "lon": -1.5, "rssi": -92, "snr": 6,
                "payload_hex": route_payload(["828f55"], 3),
            },
            {
                "id": 4, "kind": "packet", "session_id": "s2",
                "lat": 51.5, "lon": -1.5, "rssi": -93, "snr": 7,
                "payload_hex": route_payload(["828f55", "112233"], 3),
            },
        ]

        result = analyze_coverage(rows, repeaters, repeater_key=ETA1_BASE_KEY)
        eta = next(
            repeater for repeater in result["attribution"]
            if repeater["public_key"] == ETA1_BASE_KEY
        )
        self.assertEqual(eta["final_hop"]["candidate_observation_count"], 3)
        self.assertEqual(
            eta["final_hop"]["ambiguous_candidate_observation_count"], 1
        )
        self.assertEqual(
            eta["final_hop"]["unique_match_observation_count"], 2
        )
        self.assertEqual(
            eta["intermediate_hop"]["candidate_observation_count"], 1
        )
        self.assertEqual(result["summary"]["final_hop_status_counts"]["ambiguous"], 1)
        ambiguous_reception = result["receptions"][0]
        self.assertEqual(
            ambiguous_reception["routing"]["final_hop"]["candidate_count"], 2
        )
        self.assertNotIn(
            "candidate_repeater_keys",
            ambiguous_reception["routing"]["final_hop"],
        )
        self.assertEqual(
            result["selected_repeater_evidence"]["coverage_claim"], False
        )
        self.assertEqual(
            result["selected_repeater_evidence"]["final_hop"]["cells"][0]
            ["quality"]["observation_count"],
            3,
        )
        self.assertEqual(
            result["selected_repeater_evidence"]["intermediate_hop"]["cells"][0]
            ["quality"]["observation_count"],
            1,
        )
        self.assertEqual(
            result["survey_confidence"]["independent_reception_count"], None
        )
        self.assertTrue(result["routing_hashes"])
        self.assertNotIn("payload_hex", result["receptions"][0])

    def test_analysis_is_repeater_independent_across_regions_widths_and_routes(self):
        north_america = "a1b2c3" + "11" * 29
        prefix_collision = "a1b2dd" + "22" * 29
        australia = "cafe10" + "33" * 29
        repeaters = [
            {"public_key": north_america, "lat": 37.5, "lon": -122.2},
            {"public_key": prefix_collision, "lat": -33.8, "lon": 151.2},
            {"public_key": australia, "lat": -33.9, "lon": 151.1},
        ]
        rows = [
            {
                "id": 1, "kind": "packet", "session_id": "west",
                "lat": 37.5, "lon": -122.2, "rssi": -91, "snr": 3,
                "payload_hex": route_payload(["a1b2", "cafe"], 2, 0),
            },
            {
                "id": 2, "kind": "packet", "session_id": "east",
                "lat": -33.9, "lon": 151.1, "rssi": -84, "snr": 9,
                "payload_hex": route_payload(["cafe10"], 3, 1),
            },
            {
                "id": 3, "kind": "packet", "session_id": "east",
                "lat": 51.5, "lon": -0.1, "rssi": -105, "snr": -2,
                "payload_hex": route_payload(["a1"], 1, 1),
            },
            {
                "id": 4, "kind": "packet", "session_id": "east",
                "lat": 51.5, "lon": -0.1, "rssi": -110, "snr": -4,
                "payload_hex": route_payload(["cafe10"], 3, 2),
            },
        ]

        north_analysis = analyze_coverage(
            rows, repeaters, repeater_key=north_america
        )
        australia_analysis = analyze_coverage(
            rows, repeaters, repeater_key=australia
        )

        self.assertEqual(len(north_analysis["receptions"]), 2)
        self.assertEqual(len(australia_analysis["receptions"]), 2)
        self.assertEqual(
            north_analysis["receptions"][0]["routing"]["intermediate_hops"][0][
                "candidate_count"
            ],
            2,
        )
        self.assertEqual(
            north_analysis["receptions"][0]["routing"]["identity_status"],
            MATCH_UNIQUE,
        )
        self.assertEqual(
            north_analysis["receptions"][1]["routing"]["identity_status"],
            MATCH_AMBIGUOUS,
        )
        self.assertEqual(
            australia_analysis["receptions"][0]["routing"]["final_hop"][
                "candidate_count"
            ],
            1,
        )
        self.assertEqual(
            north_analysis["selected_repeater_evidence"]["intermediate_hop"][
                "ambiguous_candidate_observation_count"
            ],
            1,
        )
        self.assertEqual(
            australia_analysis["selected_repeater_evidence"]["final_hop"][
                "unique_match_observation_count"
            ],
            2,
        )
        self.assertEqual(north_analysis["all_packet_statistics"]["observation_count"], 4)
        self.assertNotIn(
            "candidate_repeater_keys",
            north_analysis["receptions"][0]["routing"]["intermediate_hops"][0],
        )

    def test_candidate_diagnostic_expansion_is_bounded(self):
        with mock.patch("wardriving.coverage_analysis.MAX_DIAGNOSTIC_CANDIDATES", 1):
            with self.assertRaisesRegex(ValueError, "candidate diagnostics"):
                analyze_coverage(
                    [{
                        "kind": "packet",
                        "lat": 51.5,
                        "lon": -1.5,
                        "rssi": -90,
                        "payload_hex": route_payload(["82"], 1),
                    }],
                    [
                        {"public_key": ETA1_BASE_KEY},
                        {"public_key": OTHER_82_KEY},
                    ],
                    include_candidates=True,
                )

    def test_analysis_is_deterministic_and_deduplicates_packet_records(self):
        repeaters = [{"public_key": ETA1_BASE_KEY}]
        observation = {
            "id": 1, "kind": "packet", "session_id": "survey-a",
            "ts": "same-packet", "lat": 51.5, "lon": -1.5,
            "rssi": -90, "snr": 3,
            "payload_hex": route_payload(["828f55"], 3),
        }
        rows = [observation, {**observation, "id": 2}]

        first = analyze_coverage(rows, repeaters, repeater_key=ETA1_BASE_KEY)
        second = analyze_coverage(
            rows, prepare_repeater_index(repeaters), repeater_key=ETA1_BASE_KEY
        )

        self.assertEqual(first, second)
        self.assertEqual(first["summary"]["unique_observation_count"], 1)
        self.assertEqual(first["data_quality"]["diagnostics"]["duplicates"], 1)
        self.assertEqual(
            first["attribution"][0]["final_hop"]["unique_match_observation_count"],
            1,
        )

    def test_analysis_decodes_each_distinct_packet_once(self):
        observation = {
            "kind": "packet",
            "lat": 37.5,
            "lon": -122.2,
            "rssi": -90,
            "snr": 4,
            "payload_hex": route_payload(["828f55"], 3),
        }
        rows = [
            {**observation, "id": 1, "ts": "first"},
            {**observation, "id": 2, "ts": "second"},
        ]
        with mock.patch(
            "wardriving.coverage_analysis.decode_route", wraps=decode_route
        ) as decoder:
            analyze_coverage(
                rows, [{"public_key": ETA1_BASE_KEY}], repeater_key=ETA1_BASE_KEY
            )

        self.assertEqual(decoder.call_count, len(rows))

    def test_analysis_handles_unknown_and_malformed_routes(self):
        result = analyze_coverage([
            {
                "kind": "packet", "session_id": "s1", "ts": "unknown",
                "lat": 51.5, "lon": -1.5, "rssi": -90, "snr": None,
                "payload_hex": route_payload(["abcdef"], 3),
            },
            {
                "kind": "packet", "session_id": "s1", "ts": "malformed",
                "lat": 51.5, "lon": -1.5, "rssi": -90, "snr": None,
                "payload_hex": "not-hex",
            },
        ], [])

        self.assertEqual(result["summary"]["final_hop_status_counts"]["unknown"], 2)
        self.assertEqual(result["data_quality"]["diagnostics"]["unknown_route"], 2)
        self.assertEqual(
            result["data_quality"]["diagnostics"]["invalid_route_payload"], 1
        )
        self.assertEqual(
            result["routing_hashes"][0]["candidate_count"], 0
        )
        self.assertEqual(result["routing_hashes"][0]["hash"], "abcdef")
        self.assertEqual(result["attribution"], [])


if __name__ == "__main__":
    unittest.main()
