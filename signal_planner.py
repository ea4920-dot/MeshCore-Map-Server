"""Suggest repeater sites that turn weak driven places into good signal.

Only places that were actually driven count. Unvisited countryside is unknown,
so it never earns a site any credit. Reach is reduced by the extra loss measured
at existing repeaters, because terrain alone predicts far too much coverage.
"""
from collections import defaultdict
import math
from statistics import median
import time

GOOD_DBM = -110             # about 4 dB SNR in the survey data: room for fading
SENSITIVITY_DBM = -125
SQUARE_KM = 0.5
MIN_GAIN_DB = 3
MAX_SITES = 5
MAX_CANDIDATES = 140
MAX_TARGETS = 350
MAX_RANGE_KM = 30
MAX_LINK_KM = 35
LINK_CHOICES = 12
LINK_RESERVE_DB = 10
MIN_REPEATER_SPACING_KM = 0.8
MIN_SITE_SPACING_KM = 2.0
UNLINKED_CREDIT = 0.3
MIN_SQUARES = 2
SILENT_TRACK_POINTS = 3
SILENT_CREDIT = 0.5
DAY_CREDIT = {1: 0.5, 2: 0.75}
# Used only when too few repeaters were surveyed to measure it here.
ASSUMED_EXTRA_LOSS_DB = {'open': 18.0, 'town': 35.0}
_KM = 111.195


class PlannerBusy(RuntimeError):
    """The radio engine or the time allowance was unavailable."""


def distance_km(a, b):
    return math.hypot((a[0]-b[0])*_KM, (a[1]-b[1])*_KM*math.cos(math.radians((a[0]+b[0])/2)))


class Squares:
    """Roughly 500 m squares over one planning area."""

    def __init__(self, area):
        self.dlat = SQUARE_KM / _KM
        self.dlon = self.dlat / math.cos(math.radians((area['south']+area['north'])/2))

    def key(self, lat, lon):
        return math.floor(lat/self.dlat), math.floor(lon/self.dlon)

    def bounds(self, key):
        return [key[0]*self.dlat, key[1]*self.dlon, (key[0]+1)*self.dlat, (key[1]+1)*self.dlon]


def survey_squares(rows, matcher, squares):
    """Classify each driven square by the best repeater heard there."""
    signals, days, track = defaultdict(lambda: defaultdict(list)), defaultdict(set), defaultdict(int)
    places = defaultdict(list)
    for row in rows:
        key = squares.key(row['lat'], row['lon'])
        days[key].add(str(row['ts'])[:10])
        if row['kind'] == 'track':
            track[key] += 1
        elif row['rssi'] is not None:
            repeater = matcher.classify(row['payload_hex'], row['lat'], row['lon'])['repeater_key']
            signals[key][repeater].append(row['rssi'])
            places[key].append((row['lat'], row['lon']))
    result = {}
    for key, heard in signals.items():
        best = max(median(values) for values in heard.values())
        result[key] = dict(state='good' if best >= GOOD_DBM else 'weak', signal_dbm=best,
                           # A place on the road, not the middle of a field.
                           place=sorted(places[key])[len(places[key])//2])
    for key, count in track.items():
        if key in result or count < SILENT_TRACK_POINTS:
            continue
        near = [result.get((key[0]+y, key[1]+x), {}).get('state') for y in (-1, 0, 1) for x in (-1, 0, 1)]
        if 'good' in near:
            continue        # probably just no traffic while passing
        south, west, north, east = squares.bounds(key)
        result[key] = dict(state='silent', signal_dbm=None, place=((south+north)/2, (west+east)/2))
    for key, square in result.items():
        credit = DAY_CREDIT.get(len(days[key]), 1.0)
        square.update(key=key, days=len(days[key]),
                      weight=0.0 if square['state'] == 'good' else
                      credit * (SILENT_CREDIT if square['state'] == 'silent' else 1.0))
    return result


def targets_from(squares):
    """Weak squares to fix, evenly thinned if there are too many to model."""
    weak = sorted((s for s in squares.values() if s['weight'] > 0), key=lambda s: s['key'])
    if len(weak) <= MAX_TARGETS:
        return [dict(s, share=1.0) for s in weak]
    step = len(weak) / MAX_TARGETS
    return [dict(weak[int(i*step)], share=step) for i in range(MAX_TARGETS)]


def high_points(datasets, area):
    """Highest ground in each small tile of the area, as (lat, lon, metres)."""
    import numpy as np
    from rasterio import band
    from rasterio.transform import from_bounds
    from rasterio.warp import Resampling, reproject
    height_km = (area['north']-area['south'])*_KM
    width_km = (area['east']-area['west'])*_KM*math.cos(math.radians((area['south']+area['north'])/2))
    tile_km = max(1.0, math.sqrt(height_km*width_km/900))
    down, across = max(1, round(height_km/tile_km)), max(1, round(width_km/tile_km))
    cells = max(4, min(16, round(tile_km/0.1)))
    ground = np.full((down*cells, across*cells), np.nan, dtype='float32')
    transform = from_bounds(area['west'], area['south'], area['east'], area['north'], across*cells, down*cells)
    for dataset in datasets:
        layer = np.full(ground.shape, np.nan, dtype='float32')
        reproject(band(dataset, 1), layer, dst_transform=transform, dst_crs='EPSG:4326',
                  src_nodata=dataset.nodata, dst_nodata=np.nan, resampling=Resampling.average)
        ground = np.where(np.isnan(ground), layer, ground)
    points = []
    for row in range(down):
        for column in range(across):
            tile = ground[row*cells:(row+1)*cells, column*cells:(column+1)*cells]
            if np.isnan(tile).all():
                continue
            y, x = np.unravel_index(np.nanargmax(tile), tile.shape)
            lon, lat = transform * (column*cells + int(x) + .5, row*cells + int(y) + .5)
            points.append((lat, lon, float(tile[y, x])))
    return points


def existing_repeaters(directory, area, working):
    """Positions of the repeaters that are in or within link range of the area.

    working is None when it isn't known which still exist: then all of them count.
    """
    dlat = MAX_LINK_KM / _KM
    dlon = dlat / math.cos(math.radians((area['south']+area['north'])/2))
    return {r['public_key']: (r['lat'], r['lon']) for r in directory
            if r['lat'] is not None and r['lon'] is not None
            and (working is None or r['public_key'] in working.all)
            and area['south']-dlat <= r['lat'] <= area['north']+dlat
            and area['west']-dlon <= r['lon'] <= area['east']+dlon}


def shortlist(points, targets, repeaters):
    """High places near weak squares, away from repeaters that already exist."""
    if not points:
        return []
    ordered = sorted(p[2] for p in points)
    low, spread = ordered[0], max(1.0, ordered[-1]-ordered[0])
    scored = []
    for lat, lon, metres in points:
        if any(distance_km((lat, lon), r) < MIN_REPEATER_SPACING_KM for r in repeaters.values()):
            continue
        near = sum(t['weight']*t['share']*math.exp(-distance_km((lat, lon), t['place'])/5) for t in targets)
        scored.append((near*(.4 + (metres-low)/spread), lat, lon, metres))
    scored.sort(reverse=True)
    return [(lat, lon, metres) for score, lat, lon, metres in scored[:MAX_CANDIDATES] if score > 0]


def choose_sites(candidates, targets, spacing_km=MIN_SITE_SPACING_KM):
    """Pick sites one at a time, each judged on what the others leave weak."""
    remaining = dict(enumerate(targets))
    pool, chosen = list(candidates), []
    while pool and remaining and len(chosen) < MAX_SITES:
        def value(site):
            total = sum(remaining[i]['weight']*remaining[i]['share'] for i in site['fixes'] if i in remaining)
            return total * (1 if site['link']['state'] == 'pass' else UNLINKED_CREDIT)
        best = max(pool, key=value)
        fixed = [i for i in best['fixes'] if i in remaining]
        if sum(remaining[i]['share'] for i in fixed) < MIN_SQUARES:
            pool.remove(best)
            continue
        chosen.append(dict(best, fixed=fixed))
        for i in fixed:
            del remaining[i]
        pool = [s for s in pool if distance_km(s['place'], best['place']) >= spacing_km]
    return chosen


def assess_candidates(candidates, targets, repeaters, simulate, height_m, gains, extra_loss_db, deadline,
                      linkable=None):
    """Model each candidate to the weak squares and to heard repeaters.

    Only repeaters in linkable are offered as a link; None means any of them.
    """
    assessed = []
    for lat, lon, metres in candidates:
        if time.monotonic() >= deadline:
            break
        place, fixes, signals = (lat, lon), [], {}
        with simulate(place, height_m, 2) as loss_at:
            for index, target in enumerate(targets):
                if distance_km(place, target['place']) > MAX_RANGE_KM:
                    continue
                loss = loss_at(*target['place'])
                if loss is None:
                    continue
                signal = gains['walker'] - loss - extra_loss_db
                now = target['signal_dbm']
                if signal >= GOOD_DBM and (now is None or signal >= now + MIN_GAIN_DB):
                    fixes.append(index)
                    signals[index] = signal
        if fixes:
            assessed.append(dict(place=place, ground_m=metres, fixes=fixes, signals=signals))
    # Links use a mast at both ends, so they need their own simulation.
    for site in assessed:
        near = sorted((distance_km(site['place'], p), key) for key, p in repeaters.items()
                      if linkable is None or key in linkable)
        near = [(d, key) for d, key in near if d <= MAX_LINK_KM][:LINK_CHOICES]
        best = None
        if near and time.monotonic() < deadline:
            with simulate(site['place'], height_m, 10) as loss_at:
                for distance, key in near:
                    loss = loss_at(*repeaters[key])
                    if loss is not None:
                        margin = gains['repeater'] - loss - extra_loss_db - SENSITIVITY_DBM
                        if best is None or margin > best[0]:
                            best = (margin, key, distance)
        site['link'] = dict(state='unknown', public_key=None) if best is None else dict(
            state='pass' if best[0] >= LINK_RESERVE_DB else 'unknown' if best[0] >= 0 else 'fail',
            public_key=best[1], margin_db=round(best[0], 1), distance_km=round(best[2], 1))
    return assessed


def native_simulator(config, frequency_mhz):
    """Context-manager factory around the shared radio engine."""
    from contextlib import contextmanager
    from crc_engine_config import _locked_simulation

    @contextmanager
    def simulate(place, height_m, receiver_height_m):
        with _locked_simulation(config, place, height_m, receiver_height_m, frequency_mhz) as pair:
            if pair is None:
                raise PlannerBusy('Radio engine busy; try again')
            simulation = pair[1]

            def loss_at(lat, lon):
                loss = simulation.GenerateReceptionPointResult(lat, lon)
                return None if simulation.GetGenerateStatus() & 3 or not math.isfinite(loss) or loss <= 0 else loss
            yield loss_at
    return simulate


def plan(rows, matcher, repeaters, names, datasets, area, simulate, *, height_m, gains,
         extra_loss_db, deadline, linkable=None):
    """Return ranked sites and the driven squares they were judged on."""
    grid = Squares(area)
    squares = survey_squares(rows, matcher, grid)
    targets = targets_from(squares)
    candidates = shortlist(high_points(datasets, area), targets, repeaters) if targets else []
    assessed = assess_candidates(candidates, targets, repeaters, simulate, height_m, gains, extra_loss_db, deadline,
                                 linkable)
    chosen = choose_sites(assessed, targets)
    served, sites = {}, []
    for rank, site in enumerate(chosen, 1):
        for index in site['fixed']:
            served[targets[index]['key']] = rank
        count = round(sum(targets[i]['share'] for i in site['fixed']))
        link = site['link']
        sites.append(dict(
            rank=rank, site_id=f'signal-{rank}', lat=site['place'][0], lon=site['place'][1],
            ground_m=round(site['ground_m']), height_m=height_m, squares_fixed=count,
            area_fixed_km2=round(count*SQUARE_KM**2, 2),
            typical_signal_dbm=round(median(site['signals'][i] for i in site['fixed'])),
            backhaul_state={'pass': 'modelled_pass_unverified', 'fail': 'modelled_fail_requires_relay'}.get(link['state'], 'unknown'),
            network_backhaul=dict(state=link['state'], preferred_repeater_id=link['public_key'],
                                  preferred_repeater_name=names.get(link['public_key']),
                                  margin_db=link.get('margin_db'), distance_km=link.get('distance_km'))))
    states = defaultdict(int)
    for square in squares.values():
        states[square['state']] += 1
    return dict(
        recommendations=sites, good_dbm=GOOD_DBM, extra_loss_db=extra_loss_db,
        squares=[dict(bounds=[round(v, 6) for v in grid.bounds(key)], state=s['state'], days=s['days'],
                      signal_dbm=None if s['signal_dbm'] is None else round(s['signal_dbm']),
                      fixed_by=served.get(key)) for key, s in sorted(squares.items())],
        summary=dict(driven=len(squares), good=states['good'], weak=states['weak'], silent=states['silent'],
                     fixed=sum(s['squares_fixed'] for s in sites),
                     places_considered=len(candidates), existing_repeaters=len(repeaters), complete=time.monotonic() < deadline))
