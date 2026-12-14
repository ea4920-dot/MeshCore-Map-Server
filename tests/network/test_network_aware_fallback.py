from stage_c3_fixed_optimizer import choose_installations
from stage_c3_practical_selection import select_practical_installations


def test_both_rankers_prefer_supported_link_and_keep_local_alternatives():
    def option(site, height, priority, cells):
        return dict(site_id=site, lat=0, lon=0, height_m=height,
                    network_priority=priority, cells={i:[100, 'pass' if i in cells else 'fail'] for i in range(5)})
    options = [option('linked', 8, 0, {0}), option('linked', 3, 1, {0,1,2}),
               option('unknown', 8, 1, {1}), option('blocked', 8, 2, {2,3,4})]
    for rank in (choose_installations, select_practical_installations):
        selected = rank(options, {})['selected']
        assert [(s['site_id'],s['height_m']) for s in selected] == [('linked',8),('unknown',8),('blocked',8)]
