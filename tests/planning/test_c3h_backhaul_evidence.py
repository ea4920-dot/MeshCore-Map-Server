from stage_c3_backhaul_evidence import classify_directory_evidence, assess_candidate_paths
import pytest


def directory():
    return [{'public_key': 'aa', 'name': 'A'}, {'public_key': 'bb', 'name': 'B'}, {'public_key': 'cc', 'name': 'C'}]


def summary(partial=False):
    return {'scan_capped': partial, 'omitted_repeater_count': 0, 'repeaters': [
        {'public_key': 'aa', 'unique_last_hop_observations': 3, 'survey_sessions': 2},
        {'public_key': 'bb', 'unique_last_hop_observations': 1, 'survey_sessions': 1},
    ]}


def test_evidence_tiers_never_verify_activity():
    out = classify_directory_evidence(directory(), summary())['repeaters']
    assert [r['evidence_tier'] for r in out] == [
        'repeated_probabilistic_last_hop_evidence',
        'limited_probabilistic_last_hop_evidence',
        'directory_only_no_match_in_scan',
    ]
    assert all(not r['activity_verified'] and not r['transmitter_identity_verified'] for r in out)


def test_partial_scan_does_not_claim_absence():
    out = classify_directory_evidence(directory(), summary(True))
    assert out['scan_partial']
    assert out['repeaters'][2]['evidence_tier'] == 'unresolved_partial_scan'


def test_paths_keep_terrain_and_connectivity_separate():
    evidence = classify_directory_evidence(directory(), summary())
    out = assess_candidate_paths({'id': 'site1'}, [
        {'public_key': 'aa', 'status': 'terrain_clear'},
        {'public_key': 'bb', 'status': 'terrain_blocked'},
        {'public_key': 'cc', 'status': 'unassessed'},
    ], evidence)
    assert out['terrain_plausible_path_count'] == 1
    assert out['backhaul_state'] == 'unknown_unverified'
    assert all(not p['candidate_backhaul_verified'] for p in out['paths'])


def test_rejects_bad_counts_and_unknown_states():
    bad = summary()
    bad['repeaters'][0]['survey_sessions'] = 4
    with pytest.raises(ValueError):
        classify_directory_evidence(directory(), bad)
    with pytest.raises(ValueError):
        assess_candidate_paths({}, [{'status': 'verified_connected'}], {'repeaters': []})
