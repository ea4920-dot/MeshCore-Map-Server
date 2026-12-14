"""Direct checks for the extracted request validation boundary."""
import pytest
from planning.assessment_validation import (
    _assessment_number, validate_coverage_assessment_request,
    validate_coverage_comparison_request, validate_planner_coverage_request,
)


def test_invalid_requests_rejected_without_flask():
    for validate in (validate_coverage_assessment_request, validate_coverage_comparison_request):
        with pytest.raises(ValueError):
            validate({})
    with pytest.raises(ValueError):
        validate_planner_coverage_request({}, {})
    with pytest.raises(ValueError):
        _assessment_number(True, 'height')
    assert _assessment_number(12, 'height', 3, 12) == 12.0
