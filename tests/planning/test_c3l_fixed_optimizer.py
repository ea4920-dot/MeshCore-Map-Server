import pytest
from stage_c3_fixed_optimizer import choose_installations


def opt(site, height, passed, *, ids=('a','b','c')):
    return {'site_id':site,'height_m':height,'lat':51.5,'lon':-1.7,
            'cells':{c:[1000000,'pass' if c in passed else 'fail'] for c in ids}}


def test_one_height_per_site_and_distinct_coverage():
    result = choose_installations([
        opt('A',3,{'a'}), opt('A',8,{'a','b'}),
        opt('B',3,{'b'}),opt('C',5,{'c'})], {}, top_n=3)
    assert len(result['selected']) == 2
    assert result['selected'][0]['site_id'] == 'A'
    assert result['selected'][0]['height_m'] == 8
    assert result['total_distinct_modelled_area_m2'] == 3000000
    assert result['selected'][1]['site_id'] == 'C'


def test_weights_change_choice_and_no_double_count():
    result = choose_installations([opt('A',3,{'a','b'}),opt('B',3,{'c'})], {'c':4}, top_n=2)
    assert [s['site_id'] for s in result['selected']] == ['B','A']
    assert result['total_weighted_area_m2_equivalent'] == 6000000


def test_max_height_and_lower_height_tie_break():
    result = choose_installations([opt('A',15,{'a','b'}),opt('A',5,{'a'}),opt('A',3,{'a'})],{},max_height_m=8)
    assert result['selected'][0]['height_m'] == 3


def test_mismatched_grids_rejected():
    with pytest.raises(ValueError, match='grids differ'):
        choose_installations([opt('A',3,{'a'}), {'site_id':'B','height_m':5,'lat':51,'lon':-1,
                                                 'cells':{'a':[999,'pass'],'b':[1000000,'fail'],'c':[1000000,'fail']}}],{})


def test_no_positive_marginal_gain_returns_no_duplicate():
    result = choose_installations([opt('A',3,{'a'}),opt('B',3,{'a'})],{},top_n=5)
    assert len(result['selected']) == 1
