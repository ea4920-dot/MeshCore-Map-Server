import pytest
from rf.crc_engine_config import CRC_MODEL_ASSUMPTIONS, crc_model_metadata

@pytest.mark.parametrize('mode', ['legacy', 'full', 'full-validation'])
def test_configured_model_metadata(mode):
    result = crc_model_metadata({'RF_PROPAGATION_MODEL': 'crc_p1812', 'RF_CRC_ENGINE': mode})
    assert result['configured_engine'] == mode
    assert result['configured_minimum_reliability_reserve_db'] == 10
    assert result['time_percentage'] == result['location_percentage'] == 50
    assert result['verified_connectivity'] is False


def test_non_crc_and_override():
    assert crc_model_metadata({'RF_PROPAGATION_MODEL': 'strict'}) is None
    assert crc_model_metadata({'RF_PROPAGATION_MODEL': 'bullington'}) is None
    assert crc_model_metadata({'RF_PROPAGATION_MODEL': 'crc_p1812', 'RF_CRC_MIN_MARGIN_DB': '15'})['configured_minimum_reliability_reserve_db'] == 15


def test_invalid_reserve():
    with pytest.raises(ValueError):
        crc_model_metadata({'RF_PROPAGATION_MODEL': 'crc_p1812', 'RF_CRC_MIN_MARGIN_DB': 'nan'})


def test_existing_assumptions_preserved():
    assert CRC_MODEL_ASSUMPTIONS == ('CRC-Covlib P.1812-7; inland terrain only; 50% time/location; assumed DN=40, N0=320; terrain-only; configured minimum reliability reserve; endpoint losses may include residual calibration.',)
