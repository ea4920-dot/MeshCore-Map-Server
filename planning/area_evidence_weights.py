"""Bounded survey-target attribution to completed RF cell geometries.

A planning preference, not a measured coverage probability. Shared-edge points
belong to the lowest canonical cell ID and are never counted twice.
"""
from math import isfinite

MAX_TARGETS = 500
MAX_CELLS = 2500


def _on_segment(x, y, a, b):
    ax, ay = a
    bx, by = b
    cross = (x - ax) * (by - ay) - (y - ay) * (bx - ax)
    tolerance = 1e-11 * max(1.0, abs(bx - ax), abs(by - ay))
    return (abs(cross) <= tolerance and
            min(ax, bx) - tolerance <= x <= max(ax, bx) + tolerance and
            min(ay, by) - tolerance <= y <= max(ay, by) + tolerance)


def _inside_ring(x, y, ring):
    inside = False
    for a, b in zip(ring, ring[1:] + ring[:1]):
        if _on_segment(x, y, a, b):
            return True
        if (a[1] > y) != (b[1] > y):
            crossing = a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            if x < crossing:
                inside = not inside
    return inside


def _geometry_rings(cell):
    geometry = cell.get('geometry')
    if not isinstance(geometry, dict) or geometry.get('type') != 'MultiPolygon':
        return []
    rings = []
    for polygon in geometry.get('coordinates', []):
        if not polygon or not polygon[0]:
            continue
        ring = polygon[0]
        if len(ring) < 4 or any(len(p) != 2 or any(
                isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v)
                for v in p) for p in ring):
            raise ValueError('invalid RF cell polygon')
        rings.append([tuple(p) for p in ring])
    return rings


def assign_evidence_weights(cells, targets):
    """Return cell-id -> multiplier and aggregate, non-identifying diagnostics."""
    if not isinstance(cells, list) or len(cells) > MAX_CELLS:
        raise ValueError('invalid RF cell count')
    if not isinstance(targets, (list, tuple)) or len(targets) > MAX_TARGETS:
        raise ValueError('invalid survey target count')
    ordered = sorted(cells, key=lambda cell: str(cell['cell_id']))
    polygons = [(cell['cell_id'], _geometry_rings(cell)) for cell in ordered]
    weights = {cell['cell_id']: 1.0 for cell in ordered}
    matched = weak = uncertain = 0
    for target in targets:
        lat, lon, weight = target['lat'], target['lon'], target['weight']
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v)
               for v in (lat, lon, weight)) or not (-90 <= lat <= 90 and -180 <= lon <= 180 and 0 <= weight <= 1):
            raise ValueError('invalid survey target coordinates or weight')
        category = target.get('category')
        if category not in ('weak', 'uncertain_survey'):
            raise ValueError('unsupported survey target category')
        for cid, rings in polygons:
            if any(_inside_ring(lon, lat, ring) for ring in rings):
                weights[cid] = min(2.0, weights[cid] + weight)
                matched += 1
                weak += category == 'weak'
                uncertain += category == 'uncertain_survey'
                break
    return weights, {
        'target_count': len(targets), 'matched_target_count': matched,
        'unmatched_target_count': len(targets) - matched,
        'matched_weak_targets': weak, 'matched_uncertain_targets': uncertain,
        'weighted_cell_count': sum(value > 1 for value in weights.values()),
        'maximum_priority_multiplier': 2.0,
        'method': 'clipped_rf_cell_polygon; deterministic_shared_edge_ownership',
    }
