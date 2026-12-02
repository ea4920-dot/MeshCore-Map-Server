"""Deterministic protocol-valid synthetic networks for connectivity tests."""


SMALL_A = "112233" + "aa" * 29
SMALL_B = "445566" + "bb" * 29
SMALL_C = "778899" + "cc" * 29
SMALL_ETA1 = "828f55" + "11" * 29
SMALL_OTHER_82 = "82aa66" + "22" * 29


def _key_with_three_byte_prefix(index):
    return f"{index:06x}" + "00" * 29


def _key_with_two_byte_prefix(index):
    return f"{index:04x}" + "00" * 30


def route_packet(hashes, width, route_type=1, payload=b"\x00"):
    header = bytes([route_type]) + (
        b"\x11\x22\x33\x44" if route_type in (0, 3) else b""
    )
    encoded_path_length = ((width - 1) << 6) | len(hashes)
    return (
        header
        + bytes([encoded_path_length])
        + b"".join(bytes.fromhex(value) for value in hashes)
        + payload
    ).hex()


def _observation(payload_hex, observation_id, session_id, timestamp):
    return {
        "id": observation_id,
        "kind": "packet",
        "session_id": session_id,
        "ts": timestamp,
        "lat": 51.5,
        "lon": -1.5,
        "rssi": -92,
        "snr": 3.5,
        "node_id": "synthetic-receiver",
        "payload_hex": payload_hex,
    }


def small_network(dense_repeats=3):
    """Five repeaters: two inferred components plus ambiguous/unknown routes."""
    repeaters = [
        {"public_key": SMALL_A, "lat": 51.5, "lon": -1.5},
        {"public_key": SMALL_B, "lat": None, "lon": -1.4},
        {"public_key": SMALL_C, "lat": 51.6, "lon": -1.3},
        {"public_key": SMALL_ETA1, "lat": 51.7, "lon": None},
        {"public_key": SMALL_OTHER_82, "lat": None, "lon": None},
    ]
    rows = []
    next_id = 1
    three_byte_sequence = route_packet(
        [SMALL_A[:6], SMALL_B[:6], SMALL_C[:6]],
        width=3,
        route_type=0,
    )
    for repeat in range(dense_repeats):
        rows.append(_observation(
            three_byte_sequence,
            next_id,
            f"small-survey-{repeat % 2}",
            f"small-sequence-{repeat}",
        ))
        next_id += 1

    independent_routes = (
        route_packet([SMALL_ETA1[:6], SMALL_OTHER_82[:6]], width=3),
        route_packet([SMALL_A[:4], SMALL_B[:4]], width=2),
        route_packet([SMALL_A[:2], "82", SMALL_C[:2]], width=1),
        route_packet([SMALL_A[:6], "deadbe", SMALL_C[:6]], width=3),
    )
    for route_index, payload_hex in enumerate(independent_routes):
        rows.append(_observation(
            payload_hex,
            next_id,
            "small-survey-extra",
            f"small-extra-{route_index}",
        ))
        next_id += 1

    duplicate = dict(rows[0])
    duplicate["id"] = next_id
    rows.append(duplicate)
    return repeaters, rows


def regional_network(dense_repeats=1):
    """One hundred repeaters split into two chains, using unique 2-byte hashes."""
    repeaters = []
    for index in range(100):
        if index % 9 == 0:
            lat, lon = None, None
        else:
            lat, lon = 35.0 + index / 1000, -105.0 + index / 1000
        repeaters.append({
            "public_key": _key_with_two_byte_prefix(index),
            "lat": lat,
            "lon": lon,
        })

    rows = []
    observation_id = 1
    for component_number, (first, last) in enumerate(((0, 49), (50, 99))):
        for start in range(first, last, 31):
            route_indices = range(start, min(start + 32, last + 1))
            hashes = [
                _key_with_two_byte_prefix(index)[:4]
                for index in route_indices
            ]
            payload_hex = route_packet(hashes, width=2)
            for repeat in range(dense_repeats):
                rows.append(_observation(
                    payload_hex,
                    observation_id,
                    f"regional-survey-{repeat % 4}",
                    f"regional-{component_number}-{start}-{repeat}",
                ))
                observation_id += 1
    return repeaters, rows


def large_network():
    """Four-thousand-node chain encoded in protocol-bounded 3-byte path chunks."""
    repeaters = []
    for index in range(4000):
        if index % 17 == 0:
            lat, lon = None, None
        else:
            lat = 39.0 + (index % 500) / 1000
            lon = -123.0 + (index // 500) / 1000
        repeaters.append({
            "public_key": _key_with_three_byte_prefix(index),
            "lat": lat,
            "lon": lon,
        })

    rows = []
    observation_id = 1
    for start in range(0, len(repeaters) - 1, 20):
        segment = repeaters[start:start + 21]
        payload_hex = route_packet(
            [item["public_key"][:6] for item in segment],
            width=3,
        )
        rows.append(_observation(
            payload_hex,
            observation_id,
            f"large-survey-{observation_id % 8}",
            f"large-segment-{start}",
        ))
        observation_id += 1
    return repeaters, rows


def large_network_observations(repeaters, observation_count):
    """Generate repeated two-hop evidence while staying under route-hop limits."""
    rows = []
    edge_count = len(repeaters) - 1
    for index in range(observation_count):
        edge_index = index % edge_count
        payload_hex = route_packet(
            [
                repeaters[edge_index]["public_key"][:6],
                repeaters[edge_index + 1]["public_key"][:6],
            ],
            width=3,
        )
        rows.append(_observation(
            payload_hex,
            index + 1,
            f"large-survey-{index % 8}",
            f"large-observation-{index}",
        ))
    return rows
