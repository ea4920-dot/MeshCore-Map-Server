"""C3-R1 read-only bounded observations and conservative current-coverage evidence.

No database writes, no inferred failed receptions, no single-packet 'improvements'.
This is a heuristic evidence filter, not a statistically representative sample.
"""
from collections import defaultdict
from datetime import datetime, timezone
from math import isfinite
from statistics import median

from repeater_planner import _point_in_cell, _parse_time, WEAK_RSSI_DBM, WEAK_SNR_DB

COLS = 'id,kind,ts,lat,lon,rssi,snr,payload_hex,node_id,session_id'
CURRENT_DAYS = 180
EPOCH_DAYS = 60
MIN_PACKETS = 3
MIN_SESSIONS = 2


def load_bounded_observations(db, bounds, limit):
    """Return (rows, metadata). Complete fast path; otherwise 4x4 spatial/age sample.

    Queries are bounded in returned rows; SQLite may still scan a large table if
    suitable indexes are absent. Do not call from a write transaction.
    """
    if type(limit) is not int or not 32 <= limit <= 100_000:
        raise ValueError('invalid observation limit')
    try:
        s, n, w, e = (float(bounds[k]) for k in ('south', 'north', 'west', 'east'))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('invalid planning bounds') from exc
    if not all(map(isfinite, (s, n, w, e))) or not (s < n and w < e):
        raise ValueError('invalid planning bounds')
    query = (f'SELECT {COLS} FROM observations WHERE lat BETWEEN ? AND ? '
             'AND lon BETWEEN ? AND ? ORDER BY id DESC LIMIT ?')
    initial = [dict(r) for r in db.execute(query, (s, n, w, e, limit + 1))]
    if len(initial) <= limit:
        return [_strip_id(r) for r in initial], {
            'sampled': False, 'rows_used': len(initial), 'row_limit': limit,
            'strategy': 'complete_bounded_area', 'coverage_completeness': 'complete_within_area'}

    # Fixed quota per geographic tile; recent/old row IDs offer a bounded
    # historical contrast, but do not guarantee representation of all dates.
    # Half-open bounds prevent duplicates on tile boundaries.
    tiles = 4
    result = []
    capped = 0
    for y in range(tiles):
        a = s + (n-s)*y/tiles
        b = s + (n-s)*(y+1)/tiles
        lat_op = '<=' if y == tiles-1 else '<'
        for x in range(tiles):
            c = w + (e-w)*x/tiles
            d = w + (e-w)*(x+1)/tiles
            lon_op = '<=' if x == tiles-1 else '<'
            tile = y*tiles+x
            quota = limit//16 + int(tile < limit%16)
            newer = (quota*3 + 3)//4
            older = quota-newer
            where = f'lat >= ? AND lat {lat_op} ? AND lon >= ? AND lon {lon_op} ?'
            base = f'SELECT {COLS} FROM observations WHERE {where} ORDER BY id '
            recent_rows = [dict(r) for r in db.execute(base+'DESC LIMIT ?', (a,b,c,d,newer+1))]
            capped += int(len(recent_rows)>newer)
            recent_rows = recent_rows[:newer]
            old_rows = ([dict(r) for r in db.execute(base+'ASC LIMIT ?', (a,b,c,d,older))]
                        if older else [])
            seen = {r['id'] for r in recent_rows}
            result.extend(recent_rows)
            result.extend(r for r in old_rows if r['id'] not in seen)
    # A fixed per-tile quota can leave most of the allowance unused when
    # wardriving is concentrated in only a few tiles. The initial bounded
    # newest-first query already holds limit+1 distinct in-area observations,
    # so use it to fill unused capacity without another database scan.
    # Preserve all spatial/historical selections before adding recent rows.
    spatial_rows = len(result)
    if spatial_rows < limit:
        seen = {r['id'] for r in result}
        for row in initial:
            if len(result) >= limit:
                break
            if row['id'] not in seen:
                result.append(row)
                seen.add(row['id'])
    result.sort(key=lambda r: r['id'], reverse=True)
    return [_strip_id(r) for r in result], {
        'sampled': True, 'rows_used': len(result), 'row_limit': limit,
        'strategy': '4x4_spatial_recent_and_historical_row_id_sample_with_global_fill',
        'tiles': 16, 'tiles_at_recent_cap': capped,
        'spatial_historical_rows': spatial_rows,
        'global_recent_fill_rows': len(result)-spatial_rows,
        'coverage_completeness': 'partial',
        'warning': ('Geographic and historical sample is incomplete and not statistically representative. '
                    'Unused tile quotas were filled with recent row IDs; unsampled observations '
                    'cannot establish missing reception.')}


def _strip_id(row):
    return {k:v for k,v in row.items() if k != 'id'}


def filter_current_evidence(rows, bounds, *, now=None):
    """Return (filtered_rows, metadata), conservatively identifying current weak cells.

    A cell's newest 60-day epoch (also within 180 days of now) is eligible only
    with >=3 valid packets from >=2 sessions. A later *single* strong packet
    suppresses old weak evidence rather than proving sustained improvement.
    Track-only cells never become weak targets in this model.
    """
    if now is None:
        now = datetime.now(timezone.utc).timestamp()
    if not isinstance(now, (int,float)) or not isfinite(now):
        raise ValueError('invalid current time')
    origin_lat = (bounds['south']+bounds['north'])/2
    origin_lon = (bounds['west']+bounds['east'])/2
    packets = defaultdict(list)
    for row in rows:
        if row.get('kind') != 'packet':
            continue
        lat, lon = row.get('lat'), row.get('lon')
        if (type(lat) not in (float,int) or type(lon) not in (float,int)
                or not isfinite(lat) or not isfinite(lon)):
            continue
        ts = _parse_time(row.get('ts'))
        rssi = row.get('rssi')
        if (ts is None or ts > now+86400 or type(rssi) not in (float,int)
                or not isfinite(rssi) or not -200 <= rssi <= 20):
            continue
        key = _point_in_cell(lat, lon, origin_lat, origin_lon)
        packets[key].append((ts,row))

    accepted = []
    meta = {'cells_with_packet_history':len(packets), 'current_supported_cells':0,
            'current_weak_cells':0, 'current_strong_cells':0,
            'insufficient_recent_cells':0, 'stale_cells':0,
            'older_packet_rows_excluded':0, 'unknown_time_or_track_rows_excluded':0,
            'policy': {'current_days':CURRENT_DAYS, 'epoch_days':EPOCH_DAYS,
                       'minimum_packets':MIN_PACKETS, 'minimum_sessions':MIN_SESSIONS},
            'warning': ('Current means a recent, repeated, sampled reception pattern, not verified network state. '
                        'Older or missing measurements are unknown, not proof of current weak coverage.')}
    for cell, history in packets.items():
        latest = max(ts for ts,_ in history)
        if latest < now - CURRENT_DAYS*86400:
            meta['stale_cells'] += 1
            meta['older_packet_rows_excluded'] += len(history)
            continue
        epoch = [r for ts,r in history if ts >= latest-EPOCH_DAYS*86400 and ts >= now-CURRENT_DAYS*86400]
        sessions = {str(r.get('session_id')) for r in epoch if r.get('session_id') is not None}
        meta['older_packet_rows_excluded'] += len(history)-len(epoch)
        if len(epoch) < MIN_PACKETS or len(sessions) < MIN_SESSIONS:
            meta['insufficient_recent_cells'] += 1
            continue
        # Median of session medians avoids one densely sampled journey dominating.
        by_session = defaultdict(list)
        for r in epoch:
            by_session[str(r['session_id'])].append(float(r['rssi']))
        rssi_med = median(median(v) for v in by_session.values())
        session_snrs = []
        for sid in sessions:
            snrs = [r['snr'] for r in epoch if str(r['session_id']) == sid
                    and type(r.get('snr')) in (int,float) and isfinite(r['snr'])]
            if snrs:
                session_snrs.append(median(snrs))
        snr_med = median(session_snrs) if session_snrs else None
        weak = rssi_med <= WEAK_RSSI_DBM or (snr_med is not None and snr_med <= WEAK_SNR_DB)
        meta['current_supported_cells'] += 1
        meta['current_weak_cells' if weak else 'current_strong_cells'] += 1
        # Keep only epoch rows; the existing collector uses their mean. To
        # avoid one high-volume session reversing the median decision, use a
        # synthetic normalized representative per session (real coordinates,
        # original timestamps and IDs, but session-median RSSI/SNR).
        for session, values in by_session.items():
            exemplar = next(r for r in epoch if str(r['session_id']) == session)
            copy = dict(exemplar)
            copy['rssi'] = median(values)
            session_snrs = [r['snr'] for r in epoch if str(r['session_id'])==session
                            and type(r.get('snr')) in (int,float) and isfinite(r['snr'])]
            copy['snr'] = median(session_snrs) if session_snrs else None
            accepted.append(copy)
    meta['rows_used_for_current_evidence'] = len(accepted)
    meta['unknown_time_or_track_rows_excluded'] = len(rows) - sum(len(v) for v in packets.values())
    return accepted, meta
