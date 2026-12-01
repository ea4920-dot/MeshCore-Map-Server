import json
import os
import tempfile
import unittest
from pathlib import Path

_initial_data = tempfile.TemporaryDirectory(prefix="meshcore-coverage-v2-import-")
os.environ["DATA_DIR"] = _initial_data.name

import app as server


ETA1_KEY = "828f55" + "11" * 29
COLLISION_KEY = "82" + "22" * 31


def route_payload(hops, width):
    header = b"\x00" + (b"\x00" * 4)
    encoded = ((width - 1) << 6) | len(hops)
    return (header + bytes([encoded]) + b"".join(
        bytes.fromhex(hop) for hop in hops
    ) + b"\x00").hex()


def spaced_hex(payload_hex):
    return " ".join(
        payload_hex[index:index + 2]
        for index in range(0, len(payload_hex), 2)
    )


class CoverageV2ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="meshcore-coverage-v2-test-")
        self.old_token = server.TOKEN
        server.TOKEN = "coverage-diagnostic-test-token"
        server.DB = Path(self.temp.name) / "wardriver.sqlite"
        server.init()
        with server.connect() as connection:
            connection.executemany(
                "INSERT INTO repeaters(public_key,name,lat,lon) VALUES(?,?,?,?)",
                [
                    (ETA1_KEY, "ETA1 Base", 51.5, -1.5),
                    (COLLISION_KEY, "Collision repeater", 52.0, -1.5),
                ],
            )
        self.client = server.app.test_client()

    def tearDown(self):
        server.TOKEN = self.old_token
        self.temp.cleanup()

    def add_observation(
        self,
        *,
        kind="packet",
        session="survey-a",
        ts="2026-01-01T00:00:00Z",
        lat=51.5,
        lon=-1.5,
        rssi=-90,
        snr=4,
        payload=None,
    ):
        with server.connect() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO sessions
                   (id,created_at,source,packets,track)
                   VALUES(?,?,?,?,?)""",
                (session, ts, "synthetic", 0, 0),
            )
            cursor = connection.execute(
                """INSERT INTO observations
                   (session_id,kind,ts,lat,lon,rssi,snr,payload_hex)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (session, kind, ts, lat, lon, rssi, snr, payload),
            )
            return cursor.lastrowid

    def test_v2_paginates_packets_and_leaves_existing_coverage_unchanged(self):
        self.add_observation(
            kind="track", payload=route_payload(["82"], 1), ts="track"
        )
        first_id = self.add_observation(
            payload=route_payload(["82"], 1), ts="packet-a"
        )
        second_id = self.add_observation(
            session="survey-b",
            payload=route_payload(["828f55"], 3),
            ts="packet-b",
        )

        page_one = self.client.get(
            "/api/coverage/v2?limit=1&required_snr_db=2"
        ).get_json()
        self.assertEqual(page_one["scan"]["scanned"], 1)
        self.assertTrue(page_one["scan"]["capped"])
        self.assertEqual(page_one["scan"]["next_after_id"], first_id)
        self.assertEqual(len(page_one["receptions"]), 1)
        self.assertEqual(
            page_one["cells"][0]["quality"]["median_snr_margin_db"], 2
        )
        self.assertEqual(
            page_one["receptions"][0]["routing"]["identity_status"], "ambiguous"
        )
        ambiguous_hash = next(
            item for item in page_one["routing_hashes"]
            if item["width"] == 1 and item["hash"] == "82"
        )
        self.assertEqual(
            ambiguous_hash["candidate_count"],
            2,
        )
        self.assertNotIn("candidate_repeater_keys", ambiguous_hash)
        self.assertNotIn("payload_hex", page_one["receptions"][0])
        self.assertEqual(
            page_one["all_packet_statistics"]["observation_count"], 1
        )

        page_two = self.client.get(
            f"/api/coverage/v2?limit=1&after_id={page_one['scan']['next_after_id']}"
        ).get_json()
        self.assertEqual(page_two["receptions"][0]["id"], second_id)
        self.assertFalse(page_two["scan"]["capped"])
        self.assertIsNone(page_two["scan"]["next_after_id"])
        self.assertEqual(
            page_two["receptions"][0]["routing"]["identity_status"], "unique_match"
        )

        legacy = self.client.get("/api/coverage").get_json()
        self.assertEqual(legacy["total_receptions"], 2)
        self.assertEqual(len(legacy["points"]), 2)
        self.assertEqual(legacy["heard_repeaters"][0]["likely_count"], 1)

    def test_repeater_filter_reports_ambiguous_and_unique_candidates_separately(self):
        self.add_observation(
            payload=route_payload(["82"], 1), ts="ambiguous", lat=51.501
        )
        self.add_observation(
            payload=route_payload(["828f55"], 3), ts="unique"
        )
        self.add_observation(
            payload=route_payload(["ff"], 1),
            ts="unrelated",
            lat=40.0,
            lon=-70.0,
            rssi=-50,
            snr=20,
        )

        response = self.client.get(
            f"/api/coverage/v2?repeater_key={ETA1_KEY}"
        )
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(len(result["receptions"]), 2)
        self.assertEqual(
            [row["routing"]["identity_status"] for row in result["receptions"]],
            ["ambiguous", "unique_match"],
        )
        summary = result["attribution"][0]["final_hop"]
        self.assertEqual(summary["ambiguous_candidate_observation_count"], 1)
        self.assertEqual(summary["unique_match_observation_count"], 1)
        self.assertEqual(result["attribution"][0]["identity_assurance"],
                         "probabilistic_route_evidence")
        self.assertTrue(
            result["receptions"][0]["selected_repeater_evidence"]["final_hop_compatible"]
        )
        self.assertGreater(
            result["receptions"][0]["routing"]["final_hop"][
                "selected_repeater_distance_m"
            ],
            0,
        )
        self.assertEqual(result["repeater_filter_applies_to"],
                         ["receptions", "attribution", "selected_repeater_evidence"])
        self.assertEqual(len(result["cells"]), 3)
        self.assertEqual(
            result["all_packet_statistics"]["observation_count"], 3
        )
        selected_cells = result["selected_repeater_evidence"]["final_hop"]["cells"]
        self.assertEqual(
            sum(cell["quality"]["observation_count"] for cell in selected_cells),
            2,
        )
        self.assertFalse(result["selected_repeater_evidence"]["coverage_claim"])
        self.assertNotIn(
            "candidate_repeater_keys",
            result["receptions"][0]["routing"]["final_hop"],
        )

    def test_space_separated_packet_is_decoded_by_both_coverage_endpoints(self):
        self.add_observation(
            payload=spaced_hex(route_payload(["828f55"], 3)),
        )

        v2 = self.client.get("/api/coverage/v2").get_json()
        legacy = self.client.get("/api/coverage").get_json()

        self.assertEqual(
            v2["receptions"][0]["routing"]["identity_status"],
            "unique_match",
        )
        self.assertEqual(legacy["points"][0]["evidence"], "likely")
        self.assertEqual(legacy["heard_repeaters"][0]["likely_count"], 1)

    def test_session_filter_and_invalid_measurements_are_reported_safely(self):
        self.add_observation(
            session="survey-a",
            lat=None,
            rssi=None,
            snr="invalid",
            payload=route_payload(["828f55"], 3),
        )
        self.add_observation(
            session="survey-b",
            payload=route_payload(["828f55"], 3),
            ts="valid",
        )

        response = self.client.get("/api/coverage/v2?session=survey-a")
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["scan"]["scanned"], 1)
        self.assertEqual(len(result["cells"]), 0)
        self.assertIsNone(result["receptions"][0]["lat"])
        self.assertIsNone(result["receptions"][0]["rssi"])
        self.assertIsNone(result["receptions"][0]["snr"])
        diagnostics = result["data_quality"]["diagnostics"]
        self.assertEqual(diagnostics["invalid_coordinates"], 1)
        self.assertEqual(diagnostics["invalid_rssi"], 1)
        self.assertEqual(diagnostics["invalid_snr"], 1)

        selected = self.client.get(
            f"/api/coverage/v2?session=survey-a&repeater_key={ETA1_KEY}"
        ).get_json()
        selected_reception = selected["receptions"][0]
        self.assertEqual(
            selected_reception["routing"]["final_hop"][
                "selected_repeater_compatible"
            ],
            True,
        )
        self.assertIsNone(
            selected_reception["routing"]["final_hop"].get(
                "selected_repeater_distance_m"
            )
        )
        self.assertEqual(
            selected["selected_repeater_evidence"]["final_hop"][
                "candidate_observation_count"
            ],
            1,
        )
        self.assertEqual(
            selected["selected_repeater_evidence"]["final_hop"]["cells"],
            [],
        )

    def test_empty_dataset_is_valid_and_read_only(self):
        with server.connect() as connection:
            before = tuple(connection.execute(
                "SELECT (SELECT count(*) FROM observations),"
                "(SELECT count(*) FROM sessions),"
                "(SELECT count(*) FROM repeaters)"
            ).fetchone())
        response = self.client.get("/api/coverage/v2")
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["cells"], [])
        self.assertEqual(result["receptions"], [])
        self.assertEqual(result["scan"]["scanned"], 0)
        self.assertFalse(result["scan"]["capped"])
        with server.connect() as connection:
            after = tuple(connection.execute(
                "SELECT (SELECT count(*) FROM observations),"
                "(SELECT count(*) FROM sessions),"
                "(SELECT count(*) FROM repeaters)"
            ).fetchone())
        self.assertEqual(after, before)

    def test_decoder_diagnostic_is_authenticated_bounded_aggregate_and_read_only(self):
        self.add_observation(
            session="private-session",
            payload=route_payload(["82"], 1),
            ts="private-timestamp",
        )
        self.add_observation(
            session="private-session",
            payload=spaced_hex(route_payload(["82"], 1)),
            ts="private-timestamp",
        )
        large_packet = (
            b"\x01\x3f" + b"\x82" * 63 + b"\x00" * 105
        ).hex()
        self.add_observation(
            session="private-session",
            payload=spaced_hex(large_packet),
            ts="private-timestamp",
        )
        self.add_observation(
            session="private-session",
            payload="00112233440182",
            ts="private-timestamp",
            lat=51.512345,
            lon=-1.512345,
        )
        oversized_packet = (b"\x01\x00" + b"\x00" * 253).hex()
        self.add_observation(
            session="private-session",
            payload=oversized_packet,
            ts="private-timestamp",
        )
        self.add_observation(
            session="other-session",
            payload="010282",
        )
        self.add_observation(
            kind="track",
            payload="010282",
        )
        with server.connect() as connection:
            before = tuple(connection.execute(
                "SELECT (SELECT count(*) FROM observations),"
                "(SELECT count(*) FROM sessions),"
                "(SELECT count(*) FROM repeaters)"
            ).fetchone())

        unauthorized = self.client.get(
            "/api/coverage/v2/decoder-diagnostics?limit=2"
        )
        self.assertEqual(unauthorized.status_code, 401)

        response = self.client.get(
            "/api/coverage/v2/decoder-diagnostics"
            "?session=private-session&limit=5",
            headers={
                "Authorization": f"Bearer {server.TOKEN}",
            },
        )

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertTrue(result["read_only"])
        self.assertTrue(result["aggregate_only"])
        self.assertEqual(result["scanned"], 5)
        self.assertEqual(result["strict_decoder"]["accepted_count"], 3)
        self.assertEqual(result["strict_decoder"]["rejected_count"], 2)
        self.assertEqual(
            result["strict_decoder"]["failure_reason_counts"],
            {"missing_payload": 1, "packet_too_long": 1},
        )
        self.assertEqual(result["legacy_decoder"]["accepted_count"], 5)
        self.assertEqual(result["legacy_decoder"]["rejected_count"], 0)
        self.assertEqual(
            result["legacy_decoder"]["legacy_only_accepted_count"], 2
        )
        self.assertEqual(result["sample_limit"], 5)
        formatting = result["formatting_statistics"]
        self.assertEqual(
            formatting["observations_with_ascii_whitespace"],
            2,
        )
        self.assertEqual(
            formatting["odd_text_length_with_valid_byte_parse_observations"],
            2,
        )
        self.assertEqual(
            formatting["text_over_508_chars_observations"],
            2,
        )
        self.assertEqual(
            formatting["text_over_508_chars_with_1_to_254_bytes"],
            1,
        )
        self.assertEqual(
            formatting["normalized_byte_length_buckets"]["1_to_254"],
            4,
        )
        self.assertEqual(
            formatting["normalized_byte_length_buckets"]["255_to_512"],
            1,
        )
        response_text = response.get_data(as_text=True)
        for sensitive_value in (
            "payload_hex",
            "private-session",
            "private-timestamp",
            "51.512345",
            "-1.512345",
            server.TOKEN,
        ):
            self.assertNotIn(sensitive_value, response_text)
        for observation_field in ("id", "session", "lat", "lon", "ts", "rssi", "snr"):
            self.assertNotIn(observation_field, result)

        with server.connect() as connection:
            after = tuple(connection.execute(
                "SELECT (SELECT count(*) FROM observations),"
                "(SELECT count(*) FROM sessions),"
                "(SELECT count(*) FROM repeaters)"
            ).fetchone())
        self.assertEqual(after, before)

    def test_decoder_diagnostic_rejects_invalid_and_over_limit_parameters(self):
        headers = {"Authorization": f"Bearer {server.TOKEN}"}
        for query in (
            "?limit=0",
            "?limit=101",
            "?limit=1&limit=2",
            "?unknown=1",
            "?session=",
        ):
            with self.subTest(query=query):
                response = self.client.get(
                    "/api/coverage/v2/decoder-diagnostics" + query,
                    headers=headers,
                )
                self.assertEqual(response.status_code, 400)

    def test_query_parameters_are_validated(self):
        invalid_queries = [
            "?unknown=1",
            "?limit=0",
            "?limit=10001",
            "?limit=1.5",
            "?after_id=-1",
            "?cell_size_m=0",
            "?required_snr_db=inf",
            "?diagnostic=2",
            "?diagnostic=1&limit=101",
            f"?repeater_key={ETA1_KEY.upper()}",
            "?session=",
            f"?limit=1&limit=2",
        ]
        for query in invalid_queries:
            with self.subTest(query=query):
                response = self.client.get("/api/coverage/v2" + query)
                self.assertEqual(response.status_code, 400)
        not_found = self.client.get(
            f"/api/coverage/v2?repeater_key={'ab' * 32}"
        )
        self.assertEqual(not_found.status_code, 404)

    def test_candidate_diagnostic_mode_is_explicit_and_bounded(self):
        self.add_observation(payload=route_payload(["82"], 1), ts="ambiguous")

        compact = self.client.get("/api/coverage/v2?limit=1").get_json()
        diagnostic = self.client.get(
            "/api/coverage/v2?limit=1&diagnostic=1"
        ).get_json()

        compact_hash = next(
            item for item in compact["routing_hashes"] if item["hash"] == "82"
        )
        diagnostic_hash = next(
            item for item in diagnostic["routing_hashes"]
            if item["hash"] == "82"
        )
        self.assertNotIn("candidate_repeater_keys", compact_hash)
        self.assertEqual(
            diagnostic_hash["candidate_repeater_keys"],
            sorted([ETA1_KEY, COLLISION_KEY]),
        )
        self.assertTrue(diagnostic["diagnostic_mode"])

    def test_large_ambiguous_directory_uses_compact_selected_distance_analysis(self):
        repeaters = [
            ("82" + f"{index:062x}", f"Repeater {index}", 51.5, -1.5)
            for index in range(3800)
        ]
        selected_key = "82" + f"{0:062x}"
        with server.connect() as connection:
            connection.execute("DELETE FROM repeaters")
            connection.executemany(
                "INSERT INTO repeaters(public_key,name,lat,lon) VALUES(?,?,?,?)",
                repeaters,
            )
            connection.execute(
                "INSERT INTO sessions(id,created_at,source,packets,track) "
                "VALUES('large-survey','now','synthetic',1000,0)"
            )
            payload = route_payload(["82"] * 12, 1)
            connection.executemany(
                """INSERT INTO observations
                   (session_id,kind,ts,lat,lon,rssi,snr,payload_hex)
                   VALUES('large-survey','packet',?,51.5,-1.5,-90,5,?)""",
                [(f"packet-{index}", payload) for index in range(1000)],
            )

        response = self.client.get(
            f"/api/coverage/v2?repeater_key={selected_key}&limit=1000"
        )

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["scan"]["scanned"], 1000)
        self.assertEqual(len(result["receptions"]), 1000)
        self.assertEqual(
            result["receptions"][0]["routing"]["intermediate_hops"][0][
                "candidate_count"
            ],
            3800,
        )
        self.assertEqual(
            result["receptions"][0]["routing"]["intermediate_hops"][0][
                "selected_repeater_compatible"
            ],
            True,
        )
        self.assertNotIn(
            "candidate_repeater_keys",
            result["receptions"][0]["routing"]["intermediate_hops"][0],
        )
        serialized = json.dumps(result, separators=(",", ":"))
        self.assertLess(len(serialized), 8_000_000)


if __name__ == "__main__":
    unittest.main()
