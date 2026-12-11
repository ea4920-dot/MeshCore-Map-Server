import pytest
from stage_c3_planner_response import backhaul_assessment_status

@pytest.mark.parametrize("network, paths, expected", [
    (None, [], "not_assessed_in_web_request"),
    ([], [{"state": "pass", "preferred_repeater_id": "a"}], "insufficient_evidence"),
    (["a"], [{"state": "pass", "preferred_repeater_id": "a"}], "modelled_evidence_supported"),
    (["a"], [{"state": "pass", "preferred_repeater_id": "b"}], "insufficient_evidence"),
    (["a"], [{"state": "fail", "screened_target_count": 1}], "no_viable_backhaul"),
    (["a", "b"], [{"state": "fail", "screened_target_count": 1}], "insufficient_evidence"),
    (["a"], [{"state": "fail", "screened_target_count": 1}, {"state": "unknown"}], "insufficient_evidence"),
    (["a"], [], "insufficient_evidence"),
])
def test_response_status(network, paths, expected):
    report = {"recommendations": [{"network_backhaul": p} for p in paths]}
    if network is not None:
        report["network_aware"] = {"selected_ids": network}
    assert backhaul_assessment_status(report) == expected
