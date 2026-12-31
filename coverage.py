"""Decode MeshCore packet paths without claiming authenticated transmitter identity."""
import re


MAX_PATH_SIZE = 64
MAX_PACKET_PAYLOAD = 184
MAX_RAW_PACKET_SIZE = 1 + 4 + 1 + MAX_PATH_SIZE + MAX_PACKET_PAYLOAD
MAX_PACKET_HEX_TEXT_SIZE = 1024
_ASCII_HEX_WHITESPACE = {
    ' ': 'space',
    '\t': 'tab',
    '\n': 'line_feed',
    '\r': 'carriage_return',
    '\v': 'vertical_tab',
    '\f': 'form_feed',
}
_HEX_DIGITS = frozenset('0123456789abcdefABCDEF')


def _decode_packet_hex(payload_hex):
    if not isinstance(payload_hex, str):
        return None, 'not_string'
    if not payload_hex:
        return None, 'empty'
    if len(payload_hex) > MAX_PACKET_HEX_TEXT_SIZE:
        return None, 'hex_text_too_long'
    try:
        raw = bytes.fromhex(payload_hex)
    except ValueError:
        compact_digits = [
            char for char in payload_hex
            if char not in _ASCII_HEX_WHITESPACE
        ]
        if any(char not in _HEX_DIGITS for char in compact_digits):
            return None, 'non_hex'
        if len(compact_digits) % 2:
            return None, 'odd_hex_length'
        return None, 'invalid_hex_format'
    if not raw:
        return None, 'empty'
    if len(raw) > MAX_RAW_PACKET_SIZE:
        return None, 'packet_too_long'
    return raw, None


def _decode_route_bytes(raw):
    header = raw[0]
    payload_version = header >> 6
    if payload_version != 0:
        return None, 'unsupported_header_version'
    route_type = header & 3
    offset = 5 if route_type in (0, 3) else 1
    if route_type in (0, 3) and len(raw) < 5:
        return None, 'truncated_transport_codes'
    if len(raw) <= offset:
        return None, 'missing_path_length'

    encoded = raw[offset]
    width = (encoded >> 6) + 1
    count = encoded & 63
    path_size = count * width
    if width == 4:
        return None, 'reserved_hash_width'
    if path_size > MAX_PATH_SIZE:
        return None, 'path_exceeds_64_bytes'

    offset += 1
    payload_offset = offset + path_size
    if payload_offset > len(raw):
        return None, 'truncated_path'
    if payload_offset == len(raw):
        return None, 'missing_payload'
    if len(raw) - payload_offset > MAX_PACKET_PAYLOAD:
        return None, 'payload_exceeds_184_bytes'

    hops = [
        raw[offset + i * width:offset + (i + 1) * width].hex()
        for i in range(count)
    ]
    return {
        'route_type': route_type,
        'width': width,
        'hops': hops,
    }, None


def decode_route_with_reason(payload_hex):
    """Return a parsed route and a non-sensitive parser failure category."""
    raw, reason = _decode_packet_hex(payload_hex)
    if reason is not None:
        return None, reason
    return _decode_route_bytes(raw)


def decode_route(payload_hex):
    """Parse a complete MeshCore packet's encoded path and payload boundary."""
    route, _ = decode_route_with_reason(payload_hex)
    return route


def _legacy_decoder_accepts(payload_hex):
    """Mirror the pre-boundary-check parser for diagnostics only."""
    if not isinstance(payload_hex, str):
        return False
    try:
        raw = bytes.fromhex(payload_hex)
    except ValueError:
        return False
    if len(raw) < 2 or len(raw) > 512 or raw[0] >> 6:
        return False
    route_type = raw[0] & 3
    offset = 5 if route_type in (0, 3) else 1
    if offset >= len(raw):
        return False
    encoded = raw[offset]
    width = (encoded >> 6) + 1
    count = encoded & 63
    offset += 1
    return (
        width <= 3
        and count * width <= MAX_PATH_SIZE
        and offset + count * width <= len(raw)
    )


def diagnose_route(payload_hex):
    """Return parser outcomes without returning packet bytes or decoded hashes."""
    route, reason = decode_route_with_reason(payload_hex)
    if isinstance(payload_hex, str):
        whitespace_counts = {
            name: payload_hex.count(character)
            for character, name in _ASCII_HEX_WHITESPACE.items()
        }
        try:
            parsed = (
                bytes.fromhex(payload_hex)
                if len(payload_hex) <= MAX_PACKET_HEX_TEXT_SIZE
                else None
            )
        except ValueError:
            parsed = None
        text_length_odd = len(payload_hex) % 2 == 1
        text_over_508_chars = len(payload_hex) > MAX_RAW_PACKET_SIZE * 2
        normalized_byte_length = len(parsed) if parsed is not None else None
    else:
        whitespace_counts = {
            name: 0 for name in _ASCII_HEX_WHITESPACE.values()
        }
        parsed = None
        text_length_odd = False
        text_over_508_chars = False
        normalized_byte_length = None
    return {
        'strict_valid': route is not None,
        'failure_reason': reason,
        'legacy_accepted': _legacy_decoder_accepts(payload_hex),
        'formatting': {
            'ascii_whitespace_counts': whitespace_counts,
            'text_length_odd': text_length_odd,
            'text_over_508_chars': text_over_508_chars,
            'normalized_byte_length': normalized_byte_length,
        },
    }

def decode_discovery_reply(payload_hex):
    """Read a repeater's one-hop answer to "which repeaters can hear me?".

    It carries at least 8 bytes of the repeater's key, and how well the
    repeater heard whoever asked.
    """
    raw, reason = _decode_packet_hex(payload_hex)
    # Direct route, control packet, no hops, then "reply from a repeater".
    if reason is not None or len(raw) < 16 or raw[:3] != b'\x2e\x00\x92':
        return None
    return {
        'key_prefix': raw[8:16].hex(),
        'tag': raw[4:8].hex(),
        'uplink_snr': int.from_bytes(raw[3:4], 'big', signed=True) / 4,
    }


def classify(payload_hex, prefix_index):
    reply = decode_discovery_reply(payload_hex)
    if reply:
        matches = prefix_index.get((8, reply['key_prefix']), [])
        if len(matches) == 1:
            return {'evidence': 'likely', 'repeater_key': matches[0], 'width': 8}
        return {'evidence': 'unknown', 'repeater_key': None, 'width': None}
    route = decode_route(payload_hex)
    if not route or route['route_type'] not in (0, 1) or not route['hops']:
        return {'evidence': 'unknown', 'repeater_key': None, 'width': None}
    width = route['width']
    matches = prefix_index.get((width, route['hops'][-1]), [])
    if len(matches) == 1:
        return {'evidence': 'likely', 'repeater_key': matches[0], 'width': width}
    return {'evidence': 'ambiguous' if len(matches) > 1 else 'unknown', 'repeater_key': None, 'width': width}

def build_index(repeaters):
    index = {}
    for repeater in repeaters:
        key = repeater['public_key']
        for width in (1, 2, 3, 8):
            index.setdefault((width, key[:width * 2]), []).append(key)
    return index

def normalize_directory(document):
    entries = document.get('discovered_contacts') if isinstance(document, dict) else document
    if not isinstance(entries, list):
        raise ValueError('Expected discovered_contacts array or repeater array')
    if len(entries) > 100000:
        raise ValueError('Directory too large')
    result = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        try:
            if int(item.get('type', -1)) != 2:
                continue
        except (ValueError, TypeError):
            continue
        key = str(item.get('public_key', '')).lower()
        if not re.fullmatch(r'[a-f0-9]{64}', key):
            continue
        def coordinate(*names):
            for name in names:
                value = item.get(name)
                if value is not None and value != '':
                    try:
                        number = float(value)
                        if number == number and abs(number) != float('inf'):
                            return number
                    except (ValueError, TypeError):
                        pass
            return None
        lat, lon = coordinate('latitude', 'adv_lat', 'lat'), coordinate('longitude', 'adv_lon', 'lon')
        if lat is not None and not -90 <= lat <= 90: lat = None
        if lon is not None and not -180 <= lon <= 180: lon = None
        # 0,0 is what a node without a position advertises, not a location.
        if lat == 0 and lon == 0: lat = lon = None
        result[key] = {'public_key': key, 'name': str(item.get('name') or item.get('adv_name') or 'Unnamed repeater')[:100], 'lat': lat, 'lon': lon}
    return list(result.values())
