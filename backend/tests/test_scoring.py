import pytest

from backend.services.scoring import (
    competition_ranks,
    points_for_place,
    split_tied_points,
)


def test_first_place_scores_twenty():
    assert points_for_place(1, is_relay=False) == 20


def test_sixteenth_place_scores_one():
    assert points_for_place(16, is_relay=False) == 1


@pytest.mark.parametrize("place", [17, 40, 0, -1, None])
def test_places_outside_scoring_range_score_zero(place: int | None):
    assert points_for_place(place, is_relay=False) == 0


def test_relay_places_score_double():
    assert points_for_place(1, is_relay=True) == 40
    assert points_for_place(16, is_relay=True) == 2
    assert points_for_place(17, is_relay=True) == 0


def test_competition_ranks_share_rank_and_skip():
    ranks = competition_ranks([(10, 5000), (11, 4900), (12, 5000), (13, 5100)])
    assert dict(ranks) == {11: 1, 10: 2, 12: 2, 13: 4}


def test_competition_ranks_empty():
    assert competition_ranks([]) == []


def test_untied_ranks_get_table_points():
    assert split_tied_points([(1, 1), (2, 2), (3, 3)], is_relay=False) == {
        1: 20,
        2: 17,
        3: 16,
    }


def test_two_tied_for_third_split_third_and_fourth():
    points = split_tied_points([(1, 1), (2, 2), (3, 3), (4, 3), (5, 5)], is_relay=False)
    assert points == {1: 20, 2: 17, 3: 15.5, 4: 15.5, 5: 14}


def test_relay_tie_splits_doubled_points():
    points = split_tied_points([(1, 3), (2, 3)], is_relay=True)
    assert points == {1: 31, 2: 31}


def test_three_way_tie_crossing_sixteen_splits_with_zero():
    points = split_tied_points([(1, 15), (2, 15), (3, 15)], is_relay=False)
    assert points == {1: 1.0, 2: 1.0, 3: 1.0}


def test_tie_entirely_outside_scoring_places_is_zero():
    assert split_tied_points([(1, 17), (2, 17)], is_relay=False) == {1: 0, 2: 0}
