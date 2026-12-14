import pytest
from network.planning_evidence import summarize_evidence_provenance


def survey(packets=0, quality=0):
    return {'packet_reception_count': packets, 'evidence_quality_score': quality}


def test_no_packets_is_not_a_dead_zone():
    result = summarize_evidence_provenance(
        [{'category': 'uncertain_survey', 'survey_sessions': 3, 'weight': .35}], survey())
    assert result['survey_evidence_level'] == 'no_packet_evidence'
    assert result['track_only_uncertain_cells_multi_session'] == 1
    assert result['existing_repeater_activity'] == 'not_verified_from_directory'
    assert result['ranking_effect'] == 'none_diagnostics_only'


def test_weak_receptions_and_capped_scan():
    targets = [{'category': 'weak', 'survey_sessions': 2, 'weight': 1}]
    assert summarize_evidence_provenance(targets, survey(10, 50))['survey_evidence_level'] == 'survey_supported'
    capped = summarize_evidence_provenance(targets, survey(10, 50), observation_scan_capped=True)
    assert capped['survey_evidence_level'] == 'limited_or_capped'
    assert capped['weak_target_cells_multi_session'] == 1


def test_rejects_invalid_inputs():
    with pytest.raises(ValueError):
        summarize_evidence_provenance([{'category': 'weak', 'survey_sessions': -1, 'weight': 1}], survey())
    with pytest.raises(ValueError):
        summarize_evidence_provenance([], survey(quality=101))


def test_endpoint_exposes_only_aggregate_provenance():
    from pathlib import Path
    endpoint = (Path(__file__).resolve().parents[2] / 'planning/area_search_endpoint.py').read_text()
    assert "result['evidence_provenance'] = summarize_evidence_provenance(" in endpoint
    assert "evidence['targets'], evidence['survey'], observation_scan_capped=capped" in endpoint
