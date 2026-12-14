"""D3.2: bounded, read-only spatial joining of packet evidence to the exact RF grid.

Uses the same Lambert equal-area projection, cell IDs and clipped boundary as
coverage_grid.generate_coverage_grid. Does not modify C3 ranking, infer failed
reception, authenticate a radio hop, or assign confidence probabilities.
"""

from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime, timezone
from math import floor, hypot, isfinite

from rf.coverage_grid import (
    _densify_ring, _parse_boundary, _point_in_polygon, _project,
    _validate_projection_extent, generate_coverage_grid,
)
from network.coverage_confidence import classify_coverage_cells

MAX_D3_CELLS = 10_000
MAX_D3_OBSERVATIONS = 100_000
RECENT_DAYS = 180
MIN_RECENT_PACKETS = 3
MIN_RECENT_SURVEYS = 2


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _timestamp(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (ValueError, OverflowError, OSError):
        return None
    if result.tzinfo is None or result.utcoffset() is None:
        return None
    return result.timestamp()


def _segment_distance(point, start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    length2 = dx * dx + dy * dy
    if length2 == 0:
        return hypot(point[0] - start[0], point[1] - start[1])
    fraction = max(0., min(1., ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / length2))
    return hypot(point[0] - start[0] - fraction * dx,
                 point[1] - start[1] - fraction * dy)


def _boundary_distance(point, ring):
    return min(_segment_distance(point, ring[i], ring[(i + 1) % len(ring)])
               for i in range(len(ring)))


def _validate_grid(grid, model_cells, boundary):
    if not isinstance(grid, Mapping) or grid.get('projection') != 'spherical_lambert_azimuthal_equal_area':
        raise ValueError('requires a coverage_grid equal-area grid')
    center = grid.get('projection_center')
    if not isinstance(center, Mapping) or not _number(center.get('lon')) or not _number(center.get('lat')):
        raise ValueError('invalid grid projection center')
    center_pair = (float(center['lon']), float(center['lat']))
    size = grid.get('cell_size_m')
    if not _number(size) or not 0 < size <= 10_000_000:
        raise ValueError('invalid grid cell size')
    kind, ring, expected_center = _parse_boundary(boundary)
    _validate_projection_extent(ring, expected_center)
    if kind != grid.get('boundary_type') or any(abs(a-b) > 1e-8 for a,b in zip(expected_center, center_pair)):
        raise ValueError('boundary does not match RF grid projection')
    projected = [_project(p, center_pair) for p in _densify_ring(ring)]
    rows = grid.get('cells')
    if not isinstance(rows, list) or len(rows) > MAX_D3_CELLS or len(rows) != grid.get('cell_count'):
        raise ValueError('invalid or oversized RF grid')
    indices = {}
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError('invalid grid cell')
        r, c = row.get('grid_row'), row.get('grid_column')
        if type(r) is not int or type(c) is not int or row.get('cell_id') != (r, c):
            raise ValueError('RF cell ID does not match grid indices')
        if (r, c) in indices:
            raise ValueError('duplicate RF grid cell')
        indices[r, c] = f'{r},{c}'
    if isinstance(model_cells, (str, bytes, Mapping)):
        raise ValueError('model_cells must be a sequence of RF assessment cells')
    try:
        cells = list(model_cells)
    except TypeError as exc:
        raise ValueError('invalid model_cells') from exc
    # Reconstruct the same grid to reject a different boundary that happens to
    # share a projection center (or an altered cell index/area). Never join
    # points to a merely similar grid.
    rebuilt = generate_coverage_grid(boundary, size, max_cells=MAX_D3_CELLS)
    if rebuilt['cell_count'] != len(rows):
        raise ValueError('boundary does not reproduce RF grid')
    original_by_id = {item['cell_id']: item for item in rows}
    for actual in rebuilt['cells']:
        key = actual['cell_id']
        original = original_by_id.get(key)
        if original is None or not _number(original.get('area_m2')) or abs(
                original['area_m2'] - actual['area_m2']) > max(1e-5, actual['area_m2'] * 1e-7):
            raise ValueError('boundary does not reproduce RF cell geometry')
    if len(cells) != len(indices):
        raise ValueError('model cells do not match RF grid')
    states = {}
    for cell in cells:
        if not isinstance(cell, Mapping):
            raise ValueError('invalid model cell')
        cid = cell.get('cell_id')
        if not isinstance(cid, tuple) or len(cid) != 2 or cid not in indices or cid in states:
            raise ValueError('model cell ID does not match RF grid')
        states[cid] = {'cell_id': indices[cid], 'proposed_local_state': cell.get('proposed_local_state')}
    return float(size), projected, indices, states, center_pair


def assess_spatial_coverage(grid, model_cells, observations, *, boundary,
                            now=None, scan_completeness='unknown'):
    """Spatially classify observations using the *same* boundary and RF grid.

    GPS accuracy is interpreted as a conservative radius in projected metres.
    Only packets whose uncertainty circle fits entirely inside one clipped RF
    cell are assigned. No GPS accuracy -> unassigned, not failed reception.
    Raw coordinates, payloads, survey/session identifiers are never returned.
    """
    if scan_completeness not in ('complete', 'partial', 'unknown'):
        raise ValueError('invalid scan_completeness')
    if now is None:
        now = datetime.now(timezone.utc).timestamp()
    if not _number(now):
        raise ValueError('invalid current time')
    size, projected, ids, states, center = _validate_grid(grid, model_cells, boundary)
    if isinstance(observations, (str, bytes, Mapping)):
        raise ValueError('observations must be an iterable of rows')
    try:
        iterator = iter(observations)
    except TypeError as exc:
        raise ValueError('observations must be iterable') from exc

    mapped = defaultdict(list)
    surveys = defaultdict(set)
    recent_packets = defaultdict(int)
    legacy_packets = defaultdict(int)
    old_packets = defaultdict(int)
    counts = {'rows_scanned': 0, 'non_packet_rows': 0, 'invalid_packet_rows': 0,
              'missing_or_invalid_gps_accuracy': 0, 'outside_grid': 0,
              'uncertain_cell_assignment': 0, 'assigned_packets': 0,
              'future_packet_rows': 0}
    for row in iterator:
        counts['rows_scanned'] += 1
        if counts['rows_scanned'] > MAX_D3_OBSERVATIONS:
            raise ValueError('D3 observation cap reached; no partial result returned')
        if not isinstance(row, Mapping) or row.get('kind') != 'packet':
            counts['non_packet_rows'] += 1
            continue
        lat, lon = row.get('lat'), row.get('lon')
        ts = _timestamp(row.get('ts'))
        if (not _number(lat) or not _number(lon) or not -80 <= lat <= 80
                or not -180 <= lon <= 180 or ts is None):
            counts['invalid_packet_rows'] += 1
            continue
        if ts > now + 86400:
            counts['future_packet_rows'] += 1
            continue
        accuracy = row.get('gps_accuracy_m')
        if accuracy is None:
            accuracy = row.get('accuracy_m')
        if not _number(accuracy) or accuracy <= 0 or accuracy > 100_000:
            counts['missing_or_invalid_gps_accuracy'] += 1
            continue
        try:
            x, y = _project((lon, lat), center)
        except (ValueError, OverflowError):
            counts['outside_grid'] += 1
            continue
        key = (floor(y / size), floor(x / size))
        if key not in ids or not _point_in_polygon((x, y), projected):
            counts['outside_grid'] += 1
            continue
        # Reject uncertain points near a grid edge or the clipped survey edge.
        # The polygon is the ORIGINAL survey boundary, not triangle fragments:
        # artificial triangulation seams must not reduce GPS confidence.
        xmin, xmax = key[1] * size, (key[1] + 1) * size
        ymin, ymax = key[0] * size, (key[0] + 1) * size
        margin = min(x - xmin, xmax - x, y - ymin, ymax - y,
                     _boundary_distance((x, y), projected))
        if accuracy >= margin:
            counts['uncertain_cell_assignment'] += 1
            continue
        cid = ids[key]
        # Pass only sanitized fields to the D3.1 classifier. No raw payloads.
        mapped[cid].append({'kind': 'packet', 'lat': lat, 'lon': lon,
                            'ts': row['ts']})
        counts['assigned_packets'] += 1
        if ts < now - RECENT_DAYS * 86400:
            old_packets[cid] += 1
        else:
            recent_packets[cid] += 1
            survey = row.get('survey_id')
            if isinstance(survey, str) and survey.strip():
                surveys[cid].add(survey)
            else:
                legacy_packets[cid] += 1

    ordered = [states[key] for key in sorted(ids)]
    classification = classify_coverage_cells(ordered, mapped, scan_completeness=scan_completeness)
    for cell in classification['cells']:
        cid = cell['cell_id']
        distinct = len(surveys[cid])
        current = recent_packets[cid]
        if current >= MIN_RECENT_PACKETS and distinct >= MIN_RECENT_SURVEYS:
            quality = 'repeated_recent_reception'
        elif current and distinct:
            quality = 'limited_recent_survey_evidence'
        elif current:
            quality = 'recent_legacy_or_unidentified_survey'
        elif old_packets[cid]:
            quality = 'historical_reception_only'
        else:
            quality = 'no_spatially_qualified_reception'
        cell['recent_packet_count'] = current
        cell['historical_packet_count'] = old_packets[cid]
        cell['recent_distinct_d1_surveys'] = distinct
        cell['recent_legacy_packet_count'] = legacy_packets[cid]
        cell['evidence_quality'] = quality
        cell['survey_independence_verified'] = False
    classification['summary']['spatial_join'] = {
        **counts, 'grid_cell_size_m': size,
        'recent_days': RECENT_DAYS, 'minimum_recent_packets': MIN_RECENT_PACKETS,
        'minimum_distinct_d1_surveys': MIN_RECENT_SURVEYS,
        'gps_policy': 'accuracy radius must fit entirely inside one clipped RF cell',
    }
    classification['limitations'].extend([
        'D3.2 uses the exact RF grid projection and clipped survey boundary, not the C3 reception heuristic grid.',
        'Missing GPS accuracy and boundary-crossing uncertainty are excluded from cell attribution, not treated as RF failures.',
        'Two distinct D1 survey IDs describe repeated observations but do not authenticate independent journeys or radio paths.',
        'The 180-day recency window and 3-packet/2-survey labels are descriptive heuristics, not coverage probabilities.',
        'Partial or sampled input cannot establish missing receptions or representative spatial coverage.',
    ])
    return classification
