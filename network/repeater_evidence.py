"""D2-dev.1: read-only, passive repeater attribution eligibility.

A unique last-hop routing hash in two distinct D1 surveys is sufficient only
for *eligibility to manually confirm a location*. It does not authenticate a
transmitter, verify a link, or confirm the physical position of a repeater.

This module does not write to SQLite, expose a network endpoint or transmit RF.
"""

from collections import defaultdict
from datetime import datetime, timezone
from math import isfinite
import re

from wardriving.protocol import build_index, classify
from planning.repeater_planner import _parse_time

CURRENT_DAYS = 180
MIN_INDEPENDENT_SURVEYS = 2
DEFAULT_MAX_PACKET_ROWS = 250_000
MAX_ALLOWED_PACKET_ROWS = 1_000_000
_KEY_PATTERN = re.compile(r'^[a-f0-9]{64}$')


def assess_repeater_evidence(db, *, now=None, days=CURRENT_DAYS,
                             max_packet_rows=DEFAULT_MAX_PACKET_ROWS):
    """Return a bounded read-only evidence summary for the repeater directory.

    db: SQLite connection (preferably read-only), no special row_factory needed.
    Results include only repeaters with qualifying *likely* matches. Directory
    entries with no qualifying matches are represented by summary counts.

    If the scan limit is exceeded, positive evidence is still a valid lower
    bound, but an ineligible/absent result is explicitly *undetermined*.
    """
    if now is None:
        now = datetime.now(timezone.utc).timestamp()
    if isinstance(now, bool) or not isinstance(now, (int, float)) or not isfinite(now):
        raise ValueError('now must be a finite timestamp')
    if type(days) is not int or not 1 <= days <= 3650:
        raise ValueError('days must be an integer between 1 and 3650')
    if (type(max_packet_rows) is not int
            or not 1 <= max_packet_rows <= MAX_ALLOWED_PACKET_ROWS):
        raise ValueError('max_packet_rows is outside supported limits')

    session_columns = {row[1] for row in db.execute('PRAGMA table_info(sessions)')}
    if not {'survey_id', 'segment_index'} <= session_columns:
        raise ValueError('D1 survey columns are missing; run the D1 migration on a database COPY before auditing')

    directory = []
    for key, name in db.execute('SELECT public_key, name FROM repeaters ORDER BY public_key'):
        if not isinstance(key, str) or not _KEY_PATTERN.fullmatch(key.lower()):
            continue
        directory.append({'public_key': key.lower(), 'name': name})
    prefix_index = build_index(directory)
    matched = defaultdict(lambda: {'surveys': set(), 'packet_count': 0,
                                   'hash_widths': set(), 'last_seen': None})
    stats = {'scanned_packet_rows': 0, 'legacy_or_missing_survey_rows': 0,
             'missing_or_invalid_time_rows': 0, 'stale_or_future_rows': 0,
             'unknown_or_unsupported_route_rows': 0,
             'ambiguous_route_rows': 0, 'likely_route_rows': 0}

    # SQLite streams rows through its cursor; only per-repeater survey sets
    # are accumulated. A +1 sentinel detects an incomplete bounded scan.
    cursor = db.execute('''
        SELECT o.ts, o.payload_hex, s.survey_id, s.segment_index
        FROM observations o
        LEFT JOIN sessions s ON s.id = o.session_id
        WHERE o.kind = 'packet'
        ORDER BY o.id DESC
        LIMIT ?
    ''', (max_packet_rows + 1,))
    incomplete = False
    cutoff = now - days * 86400
    for ts, payload_hex, survey_id, segment_index in cursor:
        if stats['scanned_packet_rows'] >= max_packet_rows:
            incomplete = True
            break
        stats['scanned_packet_rows'] += 1
        # Only D1 records with both fields count as independently grouped.
        # Never infer independence from a legacy session_id.
        if (not isinstance(survey_id, str) or not survey_id
                or type(segment_index) is not int or segment_index < 0):
            stats['legacy_or_missing_survey_rows'] += 1
            continue
        observed = _parse_time(ts)
        if observed is None or not isfinite(observed):
            stats['missing_or_invalid_time_rows'] += 1
            continue
        if observed < cutoff or observed > now + 86400:
            stats['stale_or_future_rows'] += 1
            continue
        evidence = classify(payload_hex, prefix_index)
        if evidence['evidence'] == 'ambiguous':
            stats['ambiguous_route_rows'] += 1
            continue
        if evidence['evidence'] != 'likely':
            stats['unknown_or_unsupported_route_rows'] += 1
            continue
        stats['likely_route_rows'] += 1
        key = evidence['repeater_key']
        item = matched[key]
        item['surveys'].add(survey_id)
        item['packet_count'] += 1
        item['hash_widths'].add(evidence['width'])
        if item['last_seen'] is None or observed > item['last_seen']:
            item['last_seen'] = observed

    repeaters = []
    eligible_count = 0
    for entry in directory:
        item = matched.get(entry['public_key'])
        if item is None:
            continue
        survey_count = len(item['surveys'])
        eligible = survey_count >= MIN_INDEPENDENT_SURVEYS
        eligible_count += int(eligible)
        repeaters.append({
            'public_key': entry['public_key'],
            'name': entry['name'],
            'evidence_class': 'likely_last_hop_not_direct',
            'likely_packet_count': item['packet_count'],
            'independent_d1_survey_count': survey_count,
            'observed_hash_widths_bytes': sorted(item['hash_widths']),
            'last_observed_utc': datetime.fromtimestamp(
                item['last_seen'], timezone.utc).isoformat(),
            'eligible_for_location_confirmation': eligible,
            'eligibility_state': ('eligible' if eligible else
                                  'undetermined_partial_scan' if incomplete else
                                  'insufficient_independent_surveys'),
        })
    repeaters.sort(key=lambda r: (-int(r['eligible_for_location_confirmation']),
                                  -r['independent_d1_survey_count'],
                                  -r['likely_packet_count'], r['public_key']))
    return {
        'status': 'partial' if incomplete else 'complete',
        'policy': {'current_days': days,
                   'minimum_independent_d1_surveys': MIN_INDEPENDENT_SURVEYS,
                   'eligible_evidence': 'unique_last_hop_hash_match_only',
                   'legacy_sessions_eligible': False},
        'summary': {'directory_repeaters': len(directory),
                    'repeaters_with_qualifying_likely_evidence': len(repeaters),
                    'eligible_repeaters': eligible_count,
                    'unresolved_repeaters': len(directory) - eligible_count},
        'scan': {**stats, 'row_limit': max_packet_rows,
                 'complete': not incomplete,
                 'warning': ('Packet scan truncated: absence of evidence is not a negative finding.'
                             if incomplete else None)},
        'repeaters': repeaters,
        'caveat': ('Eligible means a unique last-hop route hash was observed in '
                   'at least two recorded D1 survey identities. A short hash '
                   'can collide, survey IDs are not independently authenticated, '
                   'and this does not verify direct reception, physical location '
                   'or two-way connectivity.'),
    }
