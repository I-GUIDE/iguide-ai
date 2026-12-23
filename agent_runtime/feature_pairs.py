"""Features that lie together, looked at a part of their pairs at a time (stage 385).

One process answers everybody, so no call may hold something for every pair of features. 20,000 points and
20,000 areas of 20 km make 13 million pairs, which took 2.4 GB as a joined table. scikit-learn's DBSCAN holds
the neighbours of all points at once, 1 GB for a year of one city's crimes.

* A tool that wants a number for each feature goes through ``pairs``.
* A tool whose result has a row for each pair calls ``check_room`` first.
* ``pairs_within`` counts the neighbours of points, and ``dbscan`` finds their clusters (``cluster_points``).
"""

from __future__ import annotations

import math
from typing import Any, Callable, Iterator, Tuple

from agent_runtime import turn_control

# How many pairs are held at a time, of 16 to 24 bytes each.
_AT_ONCE = 1_000_000
# How many coordinates and attributes one result may have, of about 20 bytes each.
_ROOM = 50_000_000
# How many points tell enough about the neighbours of all.
_SAMPLE = 10_000
# The neighbours that dbscan goes through in about two minutes, of the five that a tool has.
_CLUSTERED = 2_000_000_000
# What "a feature <key> an area" is when the area asks. Any other reads the same from both sides. There is no
# counterpart of contains_properly: this one also finds an area that touches the feature's outline from inside.
_FROM_THE_AREA = {"within": "contains", "contains": "within", "contains_properly": "within",
                  "covers": "covered_by", "covered_by": "covers"}


class TooLarge(ValueError):
    """A request that would hold more than one call may, with the way on."""

    def __init__(self, message: str, hint: str) -> None:
        super().__init__(message)
        self.hint = hint


def pairs(features: Any, areas: Any, predicate: str) -> Iterator[Tuple[Any, Any]]:
    """The pairs of ``geopandas.sjoin(features, areas, predicate=predicate)``, as positions in both layers and about a
    million at a time. All pairs of an area are in one part."""
    import numpy as np

    tree, shapes, step = features.sindex, areas.geometry.values, max(1, _AT_ONCE // max(1, len(features)))
    held, size = [], 0
    for at in range(0, len(shapes), step):
        turn_control.raise_if_cancelled()
        area, feature = tree.query(shapes[at:at + step], predicate=_FROM_THE_AREA.get(predicate, predicate))
        held.append((feature, area + at))
        size += len(area)
        if size >= _AT_ONCE or at + step >= len(shapes):
            yield tuple(np.concatenate(side) for side in zip(*held))
            held, size = [], 0


def check_room(left: Any, right: Any, predicate: str, numbers: Callable[[Any, Any], float], hint: str) -> None:
    """``TooLarge`` when a result with a row for each pair of a join does not fit. ``numbers(i, j)`` tells how many
    coordinates and attributes the rows of these pairs have."""
    # The layer with fewer features usually has the larger ones, and an outline is prepared once when it asks.
    turned = len(left) < len(right)
    found = held = 0
    for i, j in pairs(right, left, _FROM_THE_AREA.get(predicate, predicate)) if turned else pairs(left, right, predicate):
        found, held = found + len(i), held + (numbers(j, i) if turned else numbers(i, j))
        if held > _ROOM:
            raise TooLarge(f"the result would have a row for each of more than {found:,} pairs of features, with more than "
                           f"{_ROOM // 1_000_000} million coordinates and attributes, which does not fit", hint)


def pairs_within(coords: Any, reach_m: float, most: int) -> Tuple[int, float]:
    """How many neighbours all points together have within *reach_m*, and about the largest distance up to that at
    which they have no more than *most*, 0 when that is less than a metre. Counting them holds none. In a large layer
    a sample is asked, and all points only where that comes near *most*: a count of all takes seconds, and minutes
    where very many lie at one place."""
    import numpy as np
    from scipy.spatial import cKDTree

    tree = some = cKDTree(coords)
    if len(coords) > _SAMPLE:
        some = cKDTree(np.random.default_rng(1).choice(coords, _SAMPLE, replace=False))
    reach_m = min(reach_m, 1.001 * math.hypot(*(tree.maxes - tree.mins)))       # farther than that there is nobody

    def count(reach: float, of: Any) -> int:
        found = int(tree.count_neighbors(of, reach)) * len(coords) // of.n - len(coords)
        return found if of is tree else int(float(f"{found:.3g}"))

    def search(of: Any, high: float, room: float) -> float:
        low = 1.0
        if count(low, of) > room:
            return 0.0
        while high > 1.05 * low:        # nine counts at most
            middle = math.sqrt(low * high)
            low, high = (middle, high) if count(middle, of) <= room else (low, middle)
        return low

    found = count(reach_m, some)
    if some is not tree and found <= 1.2 * most:
        found = count(reach_m, tree)
    if found <= most:
        return found, reach_m
    fits = search(some, reach_m, most if some is tree else .95 * most)
    if some is not tree and fits and count(fits, tree) > most:
        fits = search(tree, fits, most)
    return found, fits


def dbscan(coords: Any, reach_m: float, least: int) -> Any:
    """The labels of scikit-learn's ``DBSCAN(eps=reach_m, min_samples=least)``, or ``TooLarge``."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    # Points at one place have the same neighbours and share a label, so each place is looked at once. Places are in
    # the order of their first points, which is the order of the clusters.
    _, first, place = np.unique(coords, axis=0, return_index=True, return_inverse=True)
    order = np.argsort(first)
    places, place = coords[first[order]], np.argsort(order)[place]
    found, fits = pairs_within(places, reach_m, _CLUSTERED)
    if found > _CLUSTERED:
        shorter = math.floor(fits / 10) / 100
        raise TooLarge(f"within eps_km={reach_m / 1000:g} the {len(places):,} places of these points have about "
                       f"{found / 1e6:,.0f} million neighbours, {found // len(places):,} each, and one call can go through "
                       f"{_CLUSTERED // 1_000_000:,} million",
                       (f"use eps_km={shorter:g} or less" if shorter else "too many of them lie within a few metres")
                       + ". For a map of the density use aggregate_to_grid.")
    near = cKDTree(places).query_ball_point(places, reach_m, return_length=True)
    many = near if len(places) == len(coords) else cKDTree(coords).query_ball_point(places, reach_m, return_length=True)
    core, labels = np.flatnonzero(many >= least), np.full(len(places), -1, dtype="int64")
    if not len(core):
        return labels[place]
    cores = cKDTree(places[core])

    def beside(at: Any) -> Iterator[Tuple[Any, Any]]:
        """(which of the places *at*, which core place) of all in reach of each other, in parts."""
        starts = np.flatnonzero(np.diff(np.cumsum(near[at]) // _AT_ONCE, prepend=-1))
        for start, end in zip(starts, [*starts[1:], len(at)]):
            turn_control.raise_if_cancelled()
            both = cKDTree(places[at[start:end]]).sparse_distance_matrix(cores, reach_m, output_type="ndarray")
            yield both["i"] + start, both["j"]

    # Core places in reach of each other share a cluster. Each part joins some of those that there are so far.
    cluster = np.arange(len(core))
    for i, j in beside(core):
        a, b, count = cluster[i], cluster[j], cluster.max() + 1
        new = a != b
        links = coo_matrix((new[new], (a[new], b[new])), shape=(count, count))
        cluster = connected_components(links, directed=False)[1][cluster]
    labels[core] = cluster
    # Any other place goes to the first cluster that has a core place in reach.
    rest = np.flatnonzero(many < least)
    lowest = np.full(len(rest), len(core))
    for i, j in beside(rest):
        np.minimum.at(lowest, i, cluster[j])
    labels[rest] = np.where(lowest < len(core), lowest, -1)
    return labels[place]
