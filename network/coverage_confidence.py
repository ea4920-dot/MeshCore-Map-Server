"""D3.1: conservative, read-only classification of modelled and observed RF cells.

This module does not spatially join observations to polygons. Callers must supply
packet observations already assigned to the *same* coverage grid's cell IDs.
It makes no claim about current coverage, direct repeater reception, or packet
non-reception. D3.2 will supply survey-aware spatial/evidence preparation.
"""

from collections.abc import Mapping
from datetime import datetime
from math import isfinite


_MODEL_STATES = frozenset({'pass', 'fail', 'unassessed'})
_CLASSIFICATIONS = ('observed_and_modelled', 'observed_only',
                    'modelled_only', 'insufficient_evidence')


def _cell_id(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and 0 < len(value) <= 128:
        return value
    raise ValueError('cell_id must be a non-negative integer or nonempty string (max 128)')


def _valid_packet(row):
    if not isinstance(row, Mapping) or row.get('kind') != 'packet':
        return False
    lat, lon = row.get('lat'), row.get('lon')
    if (type(lat) not in (float, int) or type(lon) not in (float, int)
            or not isfinite(lat) or not isfinite(lon)
            or not -90 <= lat <= 90 or not -180 <= lon <= 180):
        return False
    timestamp = row.get('ts')
    if not isinstance(timestamp, str) or not timestamp:
        return False
    try:
        datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
    except (ValueError, OverflowError, OSError):
        return False
    return True


def classify_coverage_cells(model_cells, observations_by_cell, *, scan_completeness='unknown'):
    """Classify cells without converting absent packets into negative evidence.

    Args:
        model_cells: iterable of coverage-assessment cell dictionaries with
            `cell_id` and `proposed_local_state` (pass/fail/unassessed).
        observations_by_cell: mapping of matching cell_id to iterable of raw
            observation dictionaries. A valid packet needs kind, GPS and ts.
        scan_completeness: 'complete', 'partial' or 'unknown'; only describes
            the supplied observation scan, NOT completeness of RF reception.

    Returns:
        JSON-serializable {cells, summary, limitations}; never includes raw
        GPS, packet contents, session IDs, or model cell geometry.
    """
    if scan_completeness not in ('complete', 'partial', 'unknown'):
        raise ValueError('invalid scan_completeness')
    if not isinstance(observations_by_cell, Mapping):
        raise ValueError('observations_by_cell must be a mapping')
    if isinstance(model_cells, (str, bytes, Mapping)):
        raise ValueError('model_cells must be an iterable of cell mappings')
    try:
        iterator = iter(model_cells)
    except TypeError as exc:
        raise ValueError('model_cells must be iterable') from exc

    cells = []
    seen = set()
    counts = dict.fromkeys(_CLASSIFICATIONS, 0)
    for cell in iterator:
        if not isinstance(cell, Mapping):
            raise ValueError('each model cell must be a mapping')
        cid = _cell_id(cell.get('cell_id'))
        if cid in seen:
            raise ValueError('duplicate cell_id')
        seen.add(cid)
        model_state = cell.get('proposed_local_state')
        if model_state not in _MODEL_STATES:
            raise ValueError('invalid proposed_local_state')
        observations = observations_by_cell.get(cid, ())
        if isinstance(observations, (str, bytes, Mapping)):
            raise ValueError('cell observations must be iterable rows')
        try:
            packet_count = sum(1 for row in observations if _valid_packet(row))
        except TypeError as exc:
            raise ValueError('cell observations must be iterable rows') from exc
        observed = packet_count > 0
        modelled = model_state == 'pass'
        if observed and modelled:
            classification = 'observed_and_modelled'
        elif observed:
            classification = 'observed_only'
        elif modelled:
            classification = 'modelled_only'
        else:
            classification = 'insufficient_evidence'
        counts[classification] += 1
        cells.append({
            'cell_id': cid,
            'classification': classification,
            'model_state': model_state,
            'observed_packet_count': packet_count,
            'observed_reception': observed,
            'modelled_rf_pass': modelled,
            'observation_scope': ('supplied_sample_only' if scan_completeness != 'complete'
                                  else 'supplied_scan_only'),
        })
    # Do not silently discard observations assigned to a different grid.
    for key in observations_by_cell:
        if _cell_id(key) not in seen:
            raise ValueError('observations reference unknown model cell_id')

    return {
        'cells': cells,
        'summary': {
            'total_cells': len(cells),
            'classification_counts': counts,
            'scan_completeness': scan_completeness,
            'policy': 'D3.1 descriptive classification; no negative reception inference',
        },
        'limitations': [
            'Packet reception is evidence at a receiver position and time, not verified continuous coverage or a direct repeater link.',
            'Modelled RF pass is a theoretical prediction, not an observed reception.',
            'A modelled fail or unassessed cell does not prove reception is impossible.',
            'No packet in supplied observations is unknown, not evidence of no RF coverage.',
            'This classification does not establish survey independence, GPS accuracy, evidence freshness or model calibration.',
        ],
    }
