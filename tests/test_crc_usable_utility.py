from stage_c3_fixed_optimizer import choose_installations
from stage_c3_practical_selection import select_practical_installations
import pytest

@pytest.mark.parametrize('select', [choose_installations, select_practical_installations])
def test_utility_is_primary_and_duplicate_benefit_is_not_counted(select):
    def option(name, utility):
        return dict(site_id=name, height_m=5, lat=51, lon=-1,
                    cells={c: [100, 'pass' if c in utility else 'fail'] for c in ('a','b','c')},
                    cell_utility=utility)
    options = [option('wide', {'a': .2, 'b': .2, 'c': .2}),
               option('strong', {'a': .9}), option('duplicate', {'a': .8}),
               option('remaining', {'b': .7})]
    result = select(options, {})
    assert [x['site_id'] for x in result['selected']] == ['strong','remaining','wide']
    assert result['total_weighted_area_m2_equivalent'] == pytest.approx(180)
    assert result['total_distinct_modelled_area_m2'] == 300
