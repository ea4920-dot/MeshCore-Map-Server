"""Resolve short last-hop IDs using reception position and prior evidence.

A 1-byte route ID is shared by many repeaters, so an ID alone rarely names one.
Receptions carrying longer, unique IDs show which repeaters are really heard in
the area. Combining that with distance resolves most short IDs.

This assumes the published repeater position is right, so it must never feed
location estimation or location confirmation; those use coverage.classify.
"""
from collections import defaultdict
from math import cos, exp, hypot, radians
from threading import Lock

from coverage import build_index, classify, decode_route

MAX_DISTANCE_KM = 60.0
DISTANCE_SCALE_KM = 7.0
# Weight of "none of these", so one distant lone candidate is not accepted.
UNLISTED_DISTANCE_KM = 45.0
# Distance assumed for a repeater known to be heard but with no position.
UNPOSITIONED_DISTANCE_KM = 10.0
PRIOR_DAY_BOOST = 30.0
MAX_BOOSTED_DAYS = 3
MIN_CONFIDENCE = 0.9
MIN_HEARD_DAYS = 2
MAX_HISTORY_PACKETS = 250_000
_KM_PER_DEGREE = 111.195

_cache_lock = Lock()
_cache = {}


def _number(value):
    return type(value) in (int, float) and value == value and abs(value) < 1e6


class RepeaterMatcher:
    """classify() by unique ID first, then by distance and heard history."""

    def __init__(self, directory, heard_days=None):
        self.index = build_index(directory)
        self.heard_days = heard_days or {}
        self.positions = {
            row['public_key']: (row['lat'], row['lon']) for row in directory
            if _number(row.get('lat')) and _number(row.get('lon'))
        }

    def classify(self, payload_hex, lat, lon):
        result = classify(payload_hex, self.index)
        result.update(match_method='id' if result['repeater_key'] else None,
                      candidate_key=None)
        if result['evidence'] != 'ambiguous' or not (_number(lat) and _number(lon)):
            return result
        key = self._nearest_supported(
            (result['width'], decode_route(payload_hex)['hops'][-1]), lat, lon)
        if key is None:
            return result
        if self.heard_days.get(key, 0) >= MIN_HEARD_DAYS:
            result.update(evidence='likely', repeater_key=key, match_method='location')
        else:
            result.update(evidence='possible', candidate_key=key, match_method='location')
        return result

    def _nearest_supported(self, route_id, lat, lon):
        lon_scale = _KM_PER_DEGREE * cos(radians(lat))
        total = exp(-UNLISTED_DISTANCE_KM / DISTANCE_SCALE_KM)
        best_key, best = None, 0.0
        for key in self.index.get(route_id, ()):
            days = self.heard_days.get(key, 0)
            position = self.positions.get(key)
            if position is None:
                if not days:
                    continue
                distance = UNPOSITIONED_DISTANCE_KM
            else:
                north = (position[0] - lat) * _KM_PER_DEGREE
                if abs(north) > MAX_DISTANCE_KM:
                    continue
                distance = hypot(north, (position[1] - lon) * lon_scale)
                if distance > MAX_DISTANCE_KM:
                    continue
            score = exp(-distance / DISTANCE_SCALE_KM) * (
                1 + PRIOR_DAY_BOOST * min(days, MAX_BOOSTED_DAYS))
            total += score
            if score > best:
                best_key, best = key, score
        if best_key not in self.positions or best < MIN_CONFIDENCE * total:
            return None
        return best_key


def heard_day_counts(rows, directory):
    """Count distinct UTC days each repeater was named by a unique 2/3-byte ID."""
    index = build_index(directory)
    days = defaultdict(set)
    for ts, payload_hex in rows:
        if not isinstance(ts, str) or len(ts) < 10:
            continue
        evidence = classify(payload_hex, index)
        if evidence['repeater_key'] and evidence['width'] >= 2:
            days[evidence['repeater_key']].add(ts[:10])
    return {key: len(value) for key, value in days.items()}


def load_matcher(db, directory):
    """Build a matcher from read-only history, reused until the data changes."""
    path = next((row[2] for row in db.execute('PRAGMA database_list')
                 if row[1] == 'main'), '')
    newest, count = db.execute(
        "SELECT MAX(id), COUNT(*) FROM observations WHERE kind='packet'").fetchone()
    fingerprint = hash(frozenset(
        (row['public_key'], row['lat'], row['lon']) for row in directory))
    signature = (newest, count, fingerprint)
    with _cache_lock:
        cached = _cache.get(path) if path else None
        if cached and cached[0] == signature:
            return cached[1]
        rows = db.execute(
            "SELECT ts, payload_hex FROM observations WHERE kind='packet' "
            'ORDER BY id DESC LIMIT ?', (MAX_HISTORY_PACKETS,))
        matcher = RepeaterMatcher(
            directory, heard_day_counts(((r[0], r[1]) for r in rows), directory))
        if path:
            _cache.clear()
            _cache[path] = (signature, matcher)
        return matcher
