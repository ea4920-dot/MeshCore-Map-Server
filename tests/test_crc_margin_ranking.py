from stage_c3_fixed_optimizer import choose_installations
from stage_c3_practical_selection import select_practical_installations


def test_equal_area_prefers_stronger_margin_without_inflating_area():
    options = [dict(site_id=name, lat=0, lon=0, height_m=5,
                    cells={1: [100, 'pass']}, cell_margins={1: margin})
               for name, margin in [('a', 12), ('b', 25)]]
    for select in (choose_installations, select_practical_installations):
        result = select(options, {1: 2})
        assert result['selected'][0]['site_id'] == 'b'
        assert result['total_distinct_modelled_area_m2'] == 100
        assert result['total_weighted_area_m2_equivalent'] == 200
