import pytest
from stage_c3_practical_selection import select_practical_installations as select


def opt(site,h,passes):
    return {'site_id':site,'lat':51.5,'lon':-1.7,'height_m':h,'cells':{(0,i):[100,'pass' if i in passes else 'fail'] for i in range(1,5)}}

def test_shorter_height_within_threshold():
    result=select([opt('A',5,[1,2,3]),opt('A',12,[1,2,3]),opt('B',5,[4])],{(0,i):1 for i in range(1,5)})
    assert result['selected'][0]['height_m']==5
    assert result['total_distinct_modelled_area_m2']==400

def test_taller_height_when_material_gain():
    result=select([opt('A',5,[1,2]),opt('A',12,[1,2,3,4])],{(0,i):1 for i in range(1,5)})
    assert result['selected'][0]['height_m']==12

def test_never_two_heights_same_site():
    result=select([opt('A',5,[1]),opt('A',12,[1,2]),opt('B',5,[3])],{(0,i):1 for i in range(1,5)})
    ids=[s['site_id'] for s in result['selected']]
    assert len(ids)==len(set(ids))

def test_reject_invalid_priority():
    with pytest.raises(ValueError):select([opt('A',5,[1])],{(0,1):float('nan')})

def test_height_cap():
    result=select([opt('A',5,[1]),opt('A',12,[1,2])],{},max_height_m=8)
    assert result['selected'][0]['height_m']==5
