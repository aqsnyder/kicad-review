"""Curves become chains of short lines: for the outline of the board, for pictures and for distances alike."""
import math

import pytest

from kicad_review import curves


def off(points, center, r):
    """How far a chain of lines is from a circle at most: at its points, and half way between them."""
    middles = [((ax + bx) / 2, (ay + by) / 2) for (ax, ay), (bx, by) in zip(points, points[1:])]
    return max(abs(math.dist(p, center) - r) for p in points + middles)


@pytest.mark.parametrize("r", [.01, .3, 5, 2000])
def test_a_circle_is_as_fine_as_it_was_asked_for(r):
    for fine in (.005, .001):
        ring = curves.circle((100, 50), r, fine=fine)
        assert off(ring + ring[:1], (100, 50), r) <= fine * 1.01 and len(ring) == len({*ring}) >= 5


@pytest.mark.parametrize("start, mid, end, turn", [
    (180, 90, 0, 180), (180, 270, 0, 180), (0, 180, 270, 270), (0, 300, 270, 90)])
def test_an_arc_goes_through_its_middle_point_whichever_way_round_that_is(start, mid, end, turn):
    three = [(100 + 5 * math.cos(math.radians(a)), 50 + 5 * math.sin(math.radians(a))) for a in (start, mid, end)]
    points = curves.arc(*three)
    assert points[0] == three[0] and points[-1] == three[2] and off(points, (100, 50), 5) < .006
    assert sum(map(math.dist, points, points[1:])) == pytest.approx(5 * math.radians(turn), abs=.01)


def test_an_arc_that_is_as_good_as_straight_is_a_line():
    assert curves.arc((0, 0), (5, 1e-12), (10, 0)) == [(0, 0), (10, 0)]


def test_an_arc_that_ends_where_it_starts_is_a_circle():
    points = curves.arc((0, 0), (10, 0), (0, 0))
    assert points[0] == points[-1] and off(points, (5, 0), 5) < .006


def test_the_length_of_a_track_and_of_an_arc():
    assert curves.length([(0, 0), (3, 4)]) == 5
    assert curves.length([(-1, 0), (0, 1), (1, 0)]) == pytest.approx(math.pi)
    assert curves.length([(1, 0), (0, 1), (0, -1)]) == pytest.approx(1.5 * math.pi)
    assert curves.length([(0, 0), (1, 0), (3, 0)]) == 3


def test_a_bezier_curve_starts_and_ends_at_its_outer_points_and_bends_towards_the_others():
    points = curves.bezier([(0, 0), (0, 10), (10, 10), (10, 0)])
    assert points[0] == (0, 0) and points[-1] == (10, 0) and max(y for _, y in points) == pytest.approx(7.5, abs=.01)
    assert curves.bezier([(1, 1), (2, 2), (3, 3), (4, 4)]) == [(1, 1), (4, 4)], "straight"


def test_absurd_sizes_do_not_fill_the_memory():
    for points in (curves.circle((0, 0), 1e15), curves.bezier([(0, 0), (1e15, 0), (0, 1e15), (1, 1)])):
        assert len(points) <= curves.MOST + 1


def test_the_middle_is_that_of_the_box():
    assert curves.box([(3, 1), (1, 9), (2, 2)]) == (1, 1, 3, 9) and curves.middle([(3, 1), (1, 9), (2, 2)]) == (2, 5)
    assert curves.middle([]) == (0, 0), "KiCad 9 keeps a zone without corners"
