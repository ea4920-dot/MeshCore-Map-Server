"""Decode MeshCore packet paths without claiming authenticated transmitter identity."""
import re


MAX_PATH_SIZE = 64
MAX_PACKET_PAYLOAD = 184
MAX_RAW_PACKET_SIZE = 1 + 4 + 1 + MAX_PATH_SIZE + MAX_PACKET_PAYLOAD
_PACKET_HEX_PATTERN = re.compile(r"(?:[a-fA-F0-9]{2})+\Z")


def decode_route_with_reason(payload_hex):
    """Return a parsed route and a non-sensitive parser failure category."""
    if not isinstance(payload_hex, str):
        return None, 'not_string'
    if not payload_hex:
        return None, 'empty'
    if len(payload_hex) > MAX_RAW_PACKET_SIZE * 2:
        return None, 'packet_too_long'
    if len(payload_hex) % 2:
        return None, 'odd_hex_length'
    if not _PACKET_HEX_PATTERN.fullmatch(payload_hex):
        return None, 'non_hex'

    raw = bytes.fromhex(payload_hex)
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
    return {
        'strict_valid': route is not None,
        'failure_reason': reason,
        'legacy_accepted': _legacy_decoder_accepts(payload_hex),
    }

def classify(payload_hex, prefix_index):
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
        for width in (1, 2, 3):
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
        result[key] = {'public_key': key, 'name': str(item.get('name') or item.get('adv_name') or 'Unnamed repeater')[:100], 'lat': lat, 'lon': lon}
    return list(result.values())
