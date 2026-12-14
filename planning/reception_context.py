"""D4: read-only, bounded, *contextual* reception evidence for C3 recommendations.

Reception near a proposed site is NOT reception from that proposed site.
This adapter never changes RF scores, ranks, candidate selection or backhaul.
"""
from datetime import datetime, timezone
from contextlib import closing
from math import isfinite
from pathlib import Path
import sqlite3

from planning.location_lab import distance_km
from planning.repeater_planner import _parse_time
from network.current_evidence import load_bounded_observations

DEFAULT_ROW_LIMIT = 5000
MAX_ROW_LIMIT = 10000
NEARBY_RADIUS_M = 1000
RECENT_DAYS = 180
MIN_RECENT_PACKETS = 3
MIN_DISTINCT_D1_SURVEYS = 2
LIMITATION = (
    "Packets were received at a survey receiver near the proposed site, "
    "not by the proposed repeater; they do not verify candidate coverage or backhaul."
)


def _valid_number(value):
    return type(value) in (int, float) and isfinite(value)


def _empty_annotation(scope, reason="no_qualifying_reception_in_supplied_sample"):
    return {
        "evidence_quality": "no_spatially_qualified_reception",
        "qualified_packet_count": 0,
        "recent_packet_count": 0,
        "historical_packet_count": 0,
        "recent_distinct_d1_surveys": 0,
        "recent_legacy_packet_count": 0,
        "observation_scope": scope,
        "reason": reason,
        "survey_independence_verified": False,
        "candidate_rf_verified": False,
    }


def _annotate(rows, sites, *, now, scope, radius_m):
    results = [_empty_annotation(scope) for _ in sites]
    survey_sets = [set() for _ in sites]
    for row in rows:
        if row.get("kind") != "packet":
            continue
        lat, lon, accuracy = (row.get("lat"), row.get("lon"), row.get("gps_accuracy_m"))
        if not (_valid_number(lat) and _valid_number(lon)
                and -90 <= lat <= 90 and -180 <= lon <= 180
                and _valid_number(accuracy) and 0 < accuracy <= 100000):
            continue
        ts = _parse_time(row.get("ts"))
        if ts is None or ts > now + 86400:
            continue
        for index, site in enumerate(sites):
            if distance_km(lat, lon, site["lat"], site["lon"]) * 1000 + accuracy > radius_m:
                continue
            a = results[index]
            a["qualified_packet_count"] += 1
            if ts >= now - RECENT_DAYS * 86400:
                a["recent_packet_count"] += 1
                survey = row.get("survey_id")
                if isinstance(survey, str) and survey.strip():
                    survey_sets[index].add(survey.strip())
                else:
                    a["recent_legacy_packet_count"] += 1
            else:
                a["historical_packet_count"] += 1

    for a, surveys in zip(results, survey_sets):
        a["recent_distinct_d1_surveys"] = len(surveys)
        if a["recent_packet_count"] >= MIN_RECENT_PACKETS and len(surveys) >= MIN_DISTINCT_D1_SURVEYS:
            a["evidence_quality"] = "repeated_recent_reception"
            a["reason"] = "multiple_self_reported_d1_surveys_near_site"
        elif a["recent_packet_count"] and surveys:
            a["evidence_quality"] = "limited_recent_survey_evidence"
            a["reason"] = "insufficient_recent_packets_or_distinct_d1_surveys"
        elif a["recent_packet_count"]:
            a["evidence_quality"] = "recent_legacy_or_unidentified_survey"
            a["reason"] = "no_identified_d1_survey"
        elif a["historical_packet_count"]:
            a["evidence_quality"] = "historical_reception_only"
            a["reason"] = "no_qualifying_recent_reception"
    return results


def assess_planner_context(database_path, bounds, recommendations, *,
                           row_limit=DEFAULT_ROW_LIMIT, now=None,
                           radius_m=NEARBY_RADIUS_M):
    """Return bounded aggregate annotations in recommendation order.

    A sampled scan cannot support absence claims. Read-only SQLite URI prevents
    accidental schema migration or creation of a database.
    """
    if type(row_limit) is not int or not 32 <= row_limit <= MAX_ROW_LIMIT:
        raise ValueError("invalid D4 row limit")
    if not _valid_number(radius_m) or not 0 < radius_m <= 5000:
        raise ValueError("invalid D4 radius")
    if not isinstance(recommendations, list) or len(recommendations) > 5:
        raise ValueError("invalid D4 recommendations")
    if now is None:
        now = datetime.now(timezone.utc).timestamp()
    if not _valid_number(now):
        raise ValueError("invalid D4 clock")
    for site in recommendations:
        if (not isinstance(site, dict) or
                not all(_valid_number(site.get(k)) for k in ("lat", "lon")) or
                not -90 <= site["lat"] <= 90 or not -180 <= site["lon"] <= 180):
            raise ValueError("invalid D4 site")
    if not recommendations:
        return {"status": "no_recommendations", "sampled": False,
                "rows_scanned": 0, "row_limit": row_limit,
                "nearby_radius_m": radius_m, "recommendations": [],
                "limitations": [LIMITATION]}
    path = Path(database_path).resolve()
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows, scan = load_bounded_observations(db, bounds, row_limit)
    scope = "partial_sample_only" if scan["sampled"] else "complete_database_area_scan_only"
    annotations = _annotate(rows, recommendations, now=now, scope=scope, radius_m=radius_m)
    return {
        "status": "partial_sample" if scan["sampled"] else "bounded_area_scan",
        "sampled": bool(scan["sampled"]),
        "rows_scanned": scan["rows_used"],
        "row_limit": row_limit,
        "nearby_radius_m": radius_m,
        "recommendations": annotations,
        "limitations": [
            LIMITATION,
            "Only observations inside the requested planning bounds are scanned.",
            "GPS uncertainty must fit entirely within the nearby-site radius.",
            "Missing GPS accuracy, track points and invalid timestamps do not count.",
            "A lack of matching packets is unknown, not evidence of no reception.",
            "Two D1 survey IDs do not authenticate independent field journeys.",
            "Sampling may omit receptions; absence and packet counts are not exhaustive." if scan["sampled"]
            else "A complete database scan does not prove continuous coverage or packet non-reception.",
        ],
    }
