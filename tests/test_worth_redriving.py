"""Weak places most likely to turn out good on another drive, grouped into stretches."""
import signal_planner as sp
from tests.test_planner_sees_live_repeaters import planner  # noqa: F401


def square(state='weak', likely_from=None):
    return dict(state=state, likely_from=likely_from)


def road(*states, y=0, x=0):
    return {(y, x + i): square(s) for i, s in enumerate(states)}


def stretches(squares, **options):
    grid = sp.Squares(dict(south=51.5, west=-1.9, north=51.7, east=-1.6))
    return sp.worth_redriving(squares, grid, {'new': 'Newcomer'}, **options)


def test_a_weak_place_among_good_ones_is_worth_another_drive():
    [found] = stretches(road('good', 'weak', 'good'))
    assert found['squares'] == 1 and 0 < found['expected_good'] < 1


def test_a_weak_place_with_one_good_neighbour_is_not():
    assert stretches(road('good', 'weak', 'weak', 'weak', 'good')) == []


def test_places_where_nothing_was_heard_are_not():
    assert stretches(road('good', 'silent', 'good')) == []


def test_a_place_a_newer_repeater_probably_covers_always_is():
    squares = {(0, 0): square('likely', 'new')}
    [found] = stretches(squares)
    assert found['likely'] == 1 and found['newer_repeaters'] == ['Newcomer']


def test_nearby_places_are_one_stretch_and_far_ones_are_not():
    near = road('good', 'weak', 'good', 'weak', 'good')          # one good square between them
    far = road('good', 'weak', 'good', x=20)
    assert [s['squares'] for s in stretches({**near, **far})] == [2, 1]


def test_the_stretch_where_most_should_turn_good_comes_first():
    three_weak = road('good', 'weak', 'good', 'weak', 'good', 'weak', 'good')
    three_likely = {(20, i): square('likely', 'new') for i in range(3)}
    assert [s['likely'] for s in stretches({**three_weak, **three_likely})] == [3, 0]


def test_the_list_is_short_enough_to_use():
    squares = {}
    for i in range(sp.MAX_STRETCHES + 5):
        squares.update(road('good', 'weak', 'good', y=i*10))
    assert len(stretches(squares)) == sp.MAX_STRETCHES


def test_it_says_exactly_which_places_to_drive():
    grid = sp.Squares(dict(south=51.5, west=-1.9, north=51.7, east=-1.6))
    [found] = stretches(road('good', 'weak', 'good', 'weak', 'good', 'weak', 'good'))
    assert found['places'] == [[round(v, 6) for v in grid.bounds((0, x))] for x in (1, 3, 5)]
    south, west, north, east = grid.bounds((0, 3))      # the middle one, not just the middle of a box
    assert south < found['lat'] < north and west < found['lon'] < east


def test_the_route_sends_the_list_without_any_dates(planner, monkeypatch):
    plan, path = planner
    monkeypatch.setattr(sp, 'REDRIVE_GOOD_NEIGHBOURS', 0)
    report = plan()
    assert report['redrive'] and report['summary']['redrive_squares'] > 0
    assert all(set(s) == {'lat', 'lon', 'places', 'squares', 'likely', 'expected_good', 'newer_repeaters'} for s in report['redrive'])


def test_the_page_has_a_place_for_the_list():
    from pathlib import Path
    root = Path(sp.__file__).parent
    page, script = (root/'templates/index.html').read_text(), (root/'static/js/repeater-planner.js').read_text()
    assert 'id="plannerRedrive"' in page and "$('plannerRedriveRows')" in script and 'report.redrive' in script
