import copy
import math
import unittest

from coverage_analysis import (
    MATCH_AMBIGUOUS,
    MATCH_UNKNOWN,
    MATCH_UNIQUE,
    aggregate_receptions,
    calculate_snr_margin,
    distance_to_candidate_repeaters,
    extract_route_candidates,
    geographical_distance_m,
)


ETA1_BASE_KEY = "828f55" + "11" * 29
OTHER_82_KEY = "82" + "22" * 31


def route_payload(hops, width, route_type=0):
    header = bytes([route_type]) + (b"\x00" * 4 if route_type in (0, 3) else b"")
    encoded = ((width - 1) << 6) | len(hops)
    return (header + bytes([encoded]) + b"".join(bytes.fromhex(hop) for hop in hops)).hex()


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

    def test_snr_margin_requires_explicit_threshold_and_rejects_invalid_values(self):
        self.assertEqual(calculate_snr_margin(7.5, 3), 4.5)
        self.assertEqual(calculate_snr_margin(-8, -10), 2)
        self.assertIsNone(calculate_snr_margin(None, 3))
        self.assertIsNone(calculate_snr_margin(float("nan"), 3))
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
        self.assertEqual(quality["median_snr_margin_db"], 4)
        self.assertEqual(quality["observation_count"], 3)
        self.assertEqual(quality["snr_observation_count"], 2)
        self.assertEqual(quality["session_count"], 3)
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


if __name__ == "__main__":
    unittest.main()
