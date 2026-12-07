"""NCAA finals scoring: points tables, places, and tie-splitting.

Places 1–16 score; anything else scores 0. Relays score double. Items
sharing a rank split the combined points of the places they occupy
(two tied for 3rd each get (16 + 15) / 2).
"""

from collections import Counter

INDIVIDUAL_POINTS = (20, 17, 16, 15, 14, 13, 12, 11, 9, 7, 6, 5, 4, 3, 2, 1)
RELAY_POINTS = tuple(2 * p for p in INDIVIDUAL_POINTS)


def points_for_place(place: int | None, is_relay: bool) -> float:
    if place is None or place < 1 or place > len(INDIVIDUAL_POINTS):
        return 0.0
    table = RELAY_POINTS if is_relay else INDIVIDUAL_POINTS
    return float(table[place - 1])


def competition_ranks(items: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Rank `(id, value)` pairs by ascending value; equal values share a rank (1, 2, 2, 4)."""
    ordered = sorted(items, key=lambda item: item[1])
    ranks: list[tuple[int, int]] = []
    for index, (item_id, value) in enumerate(ordered):
        if index > 0 and value == ordered[index - 1][1]:
            rank = ranks[-1][1]
        else:
            rank = index + 1
        ranks.append((item_id, rank))
    return ranks


def split_tied_points(ranked: list[tuple[int, int]], is_relay: bool) -> dict[int, float]:
    """Points per id from `(id, rank_or_place)` pairs within one event."""
    tie_sizes = Counter(rank for _, rank in ranked)
    points: dict[int, float] = {}
    for item_id, rank in ranked:
        size = tie_sizes[rank]
        total = sum(points_for_place(p, is_relay) for p in range(rank, rank + size))
        points[item_id] = total / size
    return points
