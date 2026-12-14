import unittest

from wardriving.protocol import (
    build_index,
    classify,
    decode_route,
    decode_route_with_reason,
    diagnose_route,
)


def meshcore_packet(route_type, hops, width=1, payload=b"\x00\x00\x00\x00"):
    header = (3 << 2) | route_type
    packet = bytearray([header])
    if route_type in (0, 3):
        packet.extend(b"\x11\x22\x33\x44")
    packet.append(((width - 1) << 6) | len(hops))
    for hop in hops:
        packet.extend(bytes.fromhex(hop))
    packet.extend(payload)
    return bytes(packet).hex()


def spaced_hex(packet_hex):
    return " ".join(packet_hex[index:index + 2] for index in range(0, len(packet_hex), 2))


class CoverageProtocolTests(unittest.TestCase):
    def test_reference_packet_layout_decodes_transport_and_path_fields(self):
        # Header=0x0c is ACK over transport-flood; four transport-code bytes
        # precede path_len, followed by one 3-byte hash and the ACK payload.
        packet = "0c1122334481828f5500000000"

        decoded = decode_route(packet)

        self.assertEqual(decoded["route_type"], 0)
        self.assertEqual(decoded["width"], 3)
        self.assertEqual(decoded["hops"], ["828f55"])

    def test_fifteen_to_twenty_nine_hops_are_protocol_plausible(self):
        for count in (15, 29):
            with self.subTest(count=count):
                decoded = decode_route(
                    meshcore_packet(1, ["82"] * count, payload=b"\x00")
                )
                self.assertEqual(len(decoded["hops"]), count)

    def test_protocol_path_byte_limits_and_encoded_widths(self):
        valid_cases = ((1, 63), (2, 32), (3, 21))
        for width, count in valid_cases:
            with self.subTest(width=width, count=count):
                packet = meshcore_packet(
                    1,
                    ["aa" * width] * count,
                    width,
                    payload=b"\x01",
                )
                self.assertEqual(len(decode_route(packet)["hops"]), count)

        invalid_path_lengths = (
            bytes((0x01, 0xC1, 0x00)),
            bytes((0x01, 0x61, 0x00)),
            bytes((0x01, 0x96, 0x00)),
        )
        for packet in invalid_path_lengths:
            with self.subTest(path_len=packet[1]):
                self.assertIsNone(decode_route(packet.hex()))

    def test_truncated_packets_empty_payload_and_oversized_payload_are_rejected(self):
        malformed = (
            "00",
            "001122",
            "0011223344",
            "0101aa",
            "0101aa",  # A path with no following payload.
            (b"\x01\x00").hex(),
            (b"\x01\x00" + b"\x00" * 185).hex(),
            (b"\x00\x00\x00\x00\x00\x00" + b"\x00" * 185).hex(),
        )
        for packet in malformed:
            with self.subTest(packet=packet):
                self.assertIsNone(decode_route(packet))

    def test_strict_and_legacy_decoder_comparison_on_protocol_fixtures(self):
        valid_packet = "0c1122334481828f5500000000"
        route_only_packet = "00112233440182"
        truncated_path_packet = "010282"

        valid_route, valid_reason = decode_route_with_reason(valid_packet)
        self.assertEqual(valid_route["hops"], ["828f55"])
        self.assertIsNone(valid_reason)
        valid_diagnosis = diagnose_route(valid_packet)
        self.assertTrue(valid_diagnosis["strict_valid"])
        self.assertIsNone(valid_diagnosis["failure_reason"])
        self.assertTrue(valid_diagnosis["legacy_accepted"])

        route_only_diagnosis = diagnose_route(route_only_packet)
        self.assertFalse(route_only_diagnosis["strict_valid"])
        self.assertEqual(route_only_diagnosis["failure_reason"], "missing_payload")
        self.assertTrue(route_only_diagnosis["legacy_accepted"])

        truncated_diagnosis = diagnose_route(truncated_path_packet)
        self.assertFalse(truncated_diagnosis["strict_valid"])
        self.assertEqual(truncated_diagnosis["failure_reason"], "truncated_path")
        self.assertFalse(truncated_diagnosis["legacy_accepted"])

    def test_space_separated_bytes_normalize_without_weakening_packet_validation(self):
        complete_packet = meshcore_packet(1, ["82"], payload=b"\x00")
        spaced_packet = spaced_hex(complete_packet)

        self.assertEqual(
            decode_route(spaced_packet),
            decode_route(complete_packet),
        )
        diagnosis = diagnose_route(spaced_packet)
        self.assertTrue(diagnosis["strict_valid"])
        self.assertTrue(diagnosis["legacy_accepted"])
        self.assertTrue(diagnosis["formatting"]["text_length_odd"])
        self.assertEqual(
            diagnosis["formatting"]["normalized_byte_length"],
            len(bytes.fromhex(complete_packet)),
        )
        self.assertEqual(
            diagnosis["formatting"]["ascii_whitespace_counts"]["space"],
            len(bytes.fromhex(complete_packet)) - 1,
        )

        self.assertEqual(
            decode_route_with_reason("010")[1],
            "odd_hex_length",
        )
        self.assertEqual(
            decode_route_with_reason("01 0 1")[1],
            "invalid_hex_format",
        )
        self.assertEqual(
            decode_route_with_reason("01zz")[1],
            "non_hex",
        )

    def test_text_length_does_not_replace_raw_packet_size_validation(self):
        large_valid_packet = meshcore_packet(
            1,
            ["82"] * 63,
            payload=b"\x00" * 105,
        )
        large_valid_text = spaced_hex(large_valid_packet)
        self.assertGreater(len(large_valid_text), 508)
        self.assertEqual(len(bytes.fromhex(large_valid_packet)), 170)
        self.assertIsNotNone(decode_route(large_valid_text))

        oversized_packet = (b"\x01\x00" + b"\x00" * 253).hex()
        oversized_diagnosis = diagnose_route(oversized_packet)
        self.assertFalse(oversized_diagnosis["strict_valid"])
        self.assertEqual(oversized_diagnosis["failure_reason"], "packet_too_long")
        self.assertTrue(oversized_diagnosis["legacy_accepted"])
        self.assertEqual(
            oversized_diagnosis["formatting"]["normalized_byte_length"],
            255,
        )

    def test_invalid_hex_reserved_header_version_and_trailing_space_are_rejected(self):
        valid = meshcore_packet(1, ["82"])
        invalid = (
            "not-hex",
            "010 82",
            "4d018200000000",
            "ff018200000000",
        )
        for packet in invalid:
            with self.subTest(packet=packet):
                self.assertIsNone(decode_route(packet))
        self.assertIsNotNone(decode_route(valid))

    def test_only_flood_route_hashes_are_used_for_coverage_classification(self):
        key = "828f55" + "11" * 29
        index = build_index([{"public_key": key}])

        for route_type in (0, 1):
            with self.subTest(route_type=route_type):
                self.assertEqual(
                    classify(
                        meshcore_packet(route_type, ["828f55"], 3), index
                    )["repeater_key"],
                    key,
                )
        for route_type in (2, 3):
            with self.subTest(route_type=route_type):
                self.assertEqual(
                    classify(
                        meshcore_packet(route_type, ["828f55"], 3), index
                    )["evidence"],
                    "unknown",
                )


if __name__ == "__main__":
    unittest.main()
