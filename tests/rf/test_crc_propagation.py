import pytest
from rf.crc_propagation import basic_loss, _engine

def test_crc_terrain_loss():
    try:
        _engine()
    except OSError:
        pytest.skip('build vendor/crc1812/build.sh first')
    args = ((51.5,-1.8),(51.5,-1.75),[0,.5,1])
    flat = basic_loss(*args,[100,100,100],3460,12,2,869.618)
    hill = basic_loss(*args,[100,160,100],3460,12,2,869.618)
    assert flat == pytest.approx(113.4288436, abs=.01)
    assert hill > flat + 20
    assert basic_loss(*args,[100,100,100],100,12,2,869.618) is None
