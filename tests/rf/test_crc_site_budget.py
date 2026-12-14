import pytest
from rf.crc_engine_config import site_work_budget
from rf.coverage_screening import create_terrain_work_budget

@pytest.mark.parametrize('engine,model,flag,expected', [
    ('legacy','crc_p1812','1',100000),
    ('full','crc_p1812','0',100000),
    ('full','crc_p1812','1',2000000),
    ('full-validation','crc_p1812','1',100000),
    ('full','strict','1',100000),
])
def test_site_budget(monkeypatch, engine, model, flag, expected):
    for key,value in [('RF_CRC_ENGINE',engine),('RF_PROPAGATION_MODEL',model),('RF_CRC_SITE_STRESS',flag)]:
        monkeypatch.setenv(key,value)
    budget = site_work_budget(100000)
    assert budget.remaining == expected
    assert budget.charge(expected)
    assert not budget.charge(1)
    assert site_work_budget(100000).remaining == expected
    with pytest.raises(ValueError):
        create_terrain_work_budget(maximum=800001)
    with pytest.raises(ValueError):
        create_terrain_work_budget(maximum=2000001,native_site=True)
