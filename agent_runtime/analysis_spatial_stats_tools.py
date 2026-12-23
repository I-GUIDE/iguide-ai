"""Spatial statistics on AREAL data — the PySAL/GeoDa half of the toolkit.

The rest of the analysis modules answer questions about geometry and points: clip this,
buffer that, how many incidents per neighborhood, where are the points densest. None of
them can answer the questions a choropleth actually provokes — "is this pattern real or
could it be noise?", "which neighborhoods are the hot spots?", "does income explain this
once I account for the fact that neighbors resemble each other?", "group these tracts into
eight contiguous regions". Those are spatial-statistics questions, and they need a spatial
weights matrix.

Engines, kept to one per job so the model is never choosing between two ways to compute the
same number:

* ``libpysal`` builds the weights; ``esda`` does global (Moran's I, Geary's C, Getis-Ord G)
  and local (LISA, Gi*) autocorrelation; ``spreg`` does the regression.
* ``pygeoda`` (GeoDa's own libgeoda core) does regionalization — SKATER/REDCAP/AZP/max-p.
  GeoDa's desktop app has no scripting interface, so this binding is the scriptable path to
  its algorithms, and they are the ones PySAL has no direct equivalent of. It runs in a process
  of its own (``analysis_regions_worker``).

Conventions follow :mod:`agent_runtime.analysis_aggregate_tools` exactly and its helpers are
reused verbatim rather than reimplemented: read anything readable via ``file_id``, do the work,
write an EPSG:4326 GeoJSON artifact plus a CSV, and return a ``map_layer`` descriptor that
:func:`agent_runtime.map_layers.build_map_layer` forwards as the ``map_layer`` SSE event. Heavy
imports stay inside the tool bodies so importing this module can never fail the agent boot, and
no tool raises: failures come back as ``{"ok": false, "error": ..., "hint": ...}``.

**Memory.** One process answers everybody, and most of these methods hold a number for every pair
of areas, for every pair of neighbours or for every reshuffled value. The limits are below the
imports, with what was measured; above one, another way gives the same answer or the refusal names
what to change (stage 383).

Two things here are easy to get wrong and are handled once, centrally, because getting them
wrong produces confident nonsense rather than an error:

**Missing values.** Dropping rows with a missing variable AFTER building the weights leaves
the matrix indexed to rows that are gone, silently pairing each observation with the wrong
neighbors. :func:`_prepare` drops first and builds the weights on the surviving subset.

**Islands.** A polygon with no neighbors has no spatial lag, so its LISA/Gi* value is
undefined and it drags the global statistic toward zero. libpysal only warns. Every tool here
reports ``islands`` in its payload, and the local tools mark those rows rather than letting
them read as "not significant".
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Iterator, List, Optional, Tuple

from agent_runtime import fork_safe
from agent_runtime.analysis_aggregate_tools import (  # reuse, do not reinvent
    _asset,
    _attribute_columns,
    _bad,
    _dumps,
    _ensure_crs,
    _fail,
    _geom_name,
    _label_column,
    _map_layer,
    _label_for,
    _num,
    _numeric_columns,
    _numeric_series,
    _open_vector,
    _source_stem,
    _stem,
    _to_metric,
    _write_csv,
    _write_geojson,
)
from agent_runtime.langchain_geo_tools import _index_attached, artifact_name, input_content_key
from agent_runtime.map_layers import content_key
from agent_runtime.tool_args import accept_null_defaults

# --- weights ------------------------------------------------------------------------

# GeoDa's own vocabulary, so a user who knows the desktop app asks for what they already know.
_WEIGHTS = ("queen", "rook", "knn", "distance_band", "kernel")
_CONTIGUITY = {"queen", "rook"}
# Row-standardisation ("r") is GeoDa's default and the only sane one for Moran's I: it makes the
# spatial lag a neighbour AVERAGE, so a tract with 3 neighbours and one with 12 are comparable.
_TRANSFORMS = ("r", "b", "v", "d", "o")
_TRANSFORM_MEANING = {"b": "binary", "r": "row-standardised", "v": "variance-stabilised",
                      "d": "doubly-standardised", "o": "original (unstandardised)"}

_SIB = ("For an uploaded shapefile, pass the .shp's file_id (or any single component) — the tool "
        "auto-finds the .shx/.dbf/.prj among the attached files. GeoJSON, GeoPackage, GeoParquet "
        "and a CSV of coordinates all work directly.")

# Areal statistics need enough observations for a permutation reference distribution to mean
# anything. Below this, report the number but say plainly that it is not inferable.
_MIN_OBS = 8

# What one call may hold: about 1 GB, whatever it was asked for.
# A pair of neighbours takes 170 to 300 bytes of a weights matrix.
_NEIGHBOUR_PAIRS = 3_000_000
# spreg's ML_Lag and ML_Error hold several matrices of areas x areas: 1.8 GB for 6,000 areas.
_DENSE_ML_AREAS = 1_000
# SKATER, REDCAP and SCHC hold 12 bytes for every pair of areas: 4.7 GB for 20,000. The tracts of any state fit.
_PAIRWISE = ("skater", "redcap", "schc")
_PAIRWISE_AREAS = 10_000
# Every reshuffling reads every pair of neighbours once, and is drawn for the area that has the most of them.
_RESHUFFLED_PAIRS = 5_000_000_000
_RESHUFFLED_NEIGHBOURS = 50_000_000
# A tool has five minutes. Reading the layer and writing the map need some of them.
_REGIONS_S = 240
_REGIONS_WORKER = Path(__file__).with_name("analysis_regions_worker.py")


class TooLarge(ValueError):
    """A request that would hold more than one call may, with the way on."""

    def __init__(self, message: str, hint: str) -> None:
        super().__init__(message)
        self.hint = hint


def _fmt(value: Any, digits: int = 4) -> Any:
    """Round for display without turning a real zero into None (``_num`` rounds to 6)."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, digits)


def _stars(p: Optional[float]) -> Optional[str]:
    """The significance band, so the answer can say "p < 0.01" without the model doing mental
    arithmetic on a float it may well round wrong."""
    if p is None:
        return None
    for cut, label in ((0.001, "p < 0.001"), (0.01, "p < 0.01"), (0.05, "p < 0.05"),
                       (0.10, "p < 0.10")):
        if p < cut:
            return label
    return "not significant (p >= 0.10)"


def _interpret_global(stat: str, value: float, expected: float, p: Optional[float]) -> str:
    """One plain sentence for a global statistic. The sign convention differs between Moran's I
    and Geary's C (Geary is INVERTED: below its expectation of 1 means clustering), which is a
    classic misreading, so the direction is spelled out here rather than left to the model."""
    if p is None or p >= 0.05:
        return (f"no statistically significant spatial pattern ({stat} = {_fmt(value)}, "
                f"expected {_fmt(expected)} under spatial randomness) — the values are "
                "consistent with being randomly arranged in space")
    if stat == "Geary's C":
        clustered = value < expected
    else:
        clustered = value > expected
    if clustered:
        return (f"significant POSITIVE spatial autocorrelation ({stat} = {_fmt(value)} vs "
                f"{_fmt(expected)} expected): similar values sit next to each other — the map "
                "is clustered, not random")
    return (f"significant NEGATIVE spatial autocorrelation ({stat} = {_fmt(value)} vs "
            f"{_fmt(expected)} expected): neighbours tend to be DISSIMILAR — a checkerboard-"
            "like pattern, which is unusual and worth double-checking against the map")


def _pairs_within(coords: Any, reach_m: float) -> Tuple[int, float]:
    """How many neighbours all points together have within *reach_m*, and about the largest distance up to that
    at which a weights matrix can hold them, 0 below a metre. Counting them holds none."""
    from scipy.spatial import cKDTree

    tree = cKDTree(coords)
    reach_m = min(reach_m, 1.001 * math.hypot(*(tree.maxes - tree.mins)))       # farther than that there is nobody

    def count(reach: float) -> int:
        return int(tree.count_neighbors(tree, reach)) - len(coords)

    pairs, low, high = count(reach_m), 1.0, reach_m
    if pairs <= _NEIGHBOUR_PAIRS:
        return pairs, reach_m
    if count(low) > _NEIGHBOUR_PAIRS:
        return pairs, 0.0
    while high > 1.05 * low:        # nine counts at most, each a second or two for 100,000 points
        middle = math.sqrt(low * high)
        low, high = (middle, high) if count(middle) <= _NEIGHBOUR_PAIRS else (low, middle)
    return pairs, low


def _hold_neighbours(areas: int, k: int) -> None:
    if areas * k > _NEIGHBOUR_PAIRS:
        raise TooLarge(f"k={k} makes {areas * k:,} pairs of neighbours for these {areas:,} areas, and a weights "
                       f"matrix may hold {_NEIGHBOUR_PAIRS:,}",
                       f"use k={_NEIGHBOUR_PAIRS // areas} or less; 4 to 10 neighbours are usual")


@contextmanager
def _weights_for(gdf: Any, kind: str, k: int, threshold_km: Optional[float],
                 transform: str, notes: List[str]) -> Iterator[Any]:
    """Yield a libpysal ``W`` for *gdf*, built the way *kind* asks for.

    Contiguity is computed on the geometry as given (topology is CRS-independent), but every
    DISTANCE-based scheme is computed in a projected CRS: a threshold or k-nearest in degrees
    silently means 111 km per unit near the equator and far less near the poles.
    """
    from libpysal import weights

    kind = str(kind or "queen").strip().lower()
    if kind not in _WEIGHTS:
        raise ValueError(f"unsupported weights {kind!r}; use one of {list(_WEIGHTS)}")

    frame = gdf
    if kind not in _CONTIGUITY:
        frame, _ = _to_metric(gdf, notes, "layer")
        # Distance/knn need a single representative coordinate per feature; polygons get their
        # representative point (guaranteed inside the shape, unlike a concave polygon's centroid).
        types = {str(t) for t in frame.geom_type.dropna().unique()}
        if types - {"Point"}:
            frame = frame.copy()
            frame[_geom_name(frame)] = frame.representative_point()
    else:
        types = {str(t) for t in gdf.geom_type.dropna().unique()}
        if types and not (types & {"Polygon", "MultiPolygon"}):
            raise ValueError(
                f"{kind} contiguity needs POLYGONS, but this layer is {'/'.join(sorted(types))}"
                " — for points use weights='knn' (k nearest) or 'distance_band'")

    import warnings

    with warnings.catch_warnings():
        # The island warning is surfaced as structured `islands` output instead.
        warnings.simplefilter("ignore")
        if kind == "queen":
            w = weights.Queen.from_dataframe(frame, use_index=True)
        elif kind == "rook":
            w = weights.Rook.from_dataframe(frame, use_index=True)
        elif kind == "knn":
            kk = max(1, min(int(k), max(1, len(frame) - 1)))
            if kk != int(k):
                notes.append(f"k was clipped from {k} to {kk} (a layer of {len(frame)} features "
                             "cannot have more neighbours than that)")
            _hold_neighbours(len(frame), kk)
            w = weights.KNN.from_dataframe(frame, k=kk, use_index=True)
        elif kind == "distance_band":
            coords = [(geom.x, geom.y) for geom in frame.geometry]
            if threshold_km is None:
                # min_threshold_distance guarantees every unit has >= 1 neighbour, which is the
                # only defensible automatic choice — a band that leaves islands is worse than
                # one that is slightly too generous.
                thresh = float(weights.min_threshold_distance(coords))
                # min_threshold_distance returns EXACTLY the critical neighbour distance, and
                # DistanceBand recomputes that distance on its own code path. Whether the two
                # agree to the last bit is a property of the platform: on the 8x8 test lattice
                # the margin is 0.0 m, giving 0 islands on macOS/arm64 and 1 on Linux/x86-64
                # with the same libpysal, scipy and numpy versions. A relative pad of 1e-9
                # (about 0.1 mm at 100 km) makes "no island" hold everywhere.
                thresh *= 1.0 + 1e-9
                notes.append(f"threshold_km not given; used the smallest distance that leaves no "
                             f"island ({thresh / 1000.0:.3f} km)")
                # The note reports the padded distance, a hair above the strict minimum and far
                # below its metre precision. Its wording stands because the unpadded value is not
                # reliably island-free (docs/agent-architecture-changes.md: "A promise kept by
                # rounding luck").
            else:
                thresh = float(threshold_km) * 1000.0
                if not (thresh > 0) or not math.isfinite(thresh):
                    raise ValueError(f"threshold_km must be a positive number, got {threshold_km!r}")
            pairs, fits = _pairs_within(coords, thresh)
            if pairs > _NEIGHBOUR_PAIRS:
                asked = (f"the smallest distance that leaves no area without a neighbour is {thresh / 1000.0:.3g} km, and "
                         "it" if threshold_km is None else f"threshold_km={threshold_km:g}")
                shorter = math.floor(fits / 10) / 100
                raise TooLarge(
                    f"{asked} makes {pairs:,} pairs of neighbours for these {len(frame):,} areas, about "
                    f"{pairs // len(frame):,} for each, and a weights matrix may hold {_NEIGHBOUR_PAIRS:,}",
                    (f"use threshold_km={shorter:g} or less"
                     + (" (areas farther than that from every other one are then left without a neighbour), or "
                        if threshold_km is None else ", or ") if shorter else "use ")
                    + "weights='knn', which gives every area the same number of neighbours (k=8, for example)")
            w = weights.DistanceBand.from_dataframe(frame, threshold=thresh, use_index=True,
                                                    silence_warnings=True)
        else:
            kk = max(2, min(int(k), max(2, len(frame) - 1)))
            _hold_neighbours(len(frame), kk)
            w = weights.Kernel.from_dataframe(frame, fixed=False, k=kk, use_index=True)

    tr = str(transform or "r").strip().lower()
    if tr not in _TRANSFORMS:
        raise ValueError(f"unsupported transform {tr!r}; use one of {list(_TRANSFORMS)}")
    w.transform = tr
    yield w


def _weights_key(weights: Any, k: Any, threshold_km: Any) -> Dict[str, Any]:
    """The weights a tool built, as part of its layer key: the scheme, plus only the parameter
    that scheme reads. k means nothing to queen contiguity, so a queen run that also passed
    k=8 draws the same map as one that did not, and the two must be one layer."""
    kind = str(weights or "queen").strip().lower()
    return {"weights": kind,
            "k": int(k) if kind in {"knn", "kernel"} else None,
            "threshold_km": (float(threshold_km) if kind == "distance_band"
                             and threshold_km is not None else None)}


def _weights_diagnostics(w: Any) -> Dict[str, Any]:
    """The connectivity facts that decide whether a result is trustworthy."""
    cards = list(w.cardinalities.values())
    return {
        "n": int(w.n),
        "islands": len(w.islands),
        # Islands are not the only way a graph falls apart: a layer split by water or by sliver
        # gaps can have none and still be several separate blocks. regionalize refuses that.
        "components": int(w.n_components),
        "min_neighbors": int(min(cards)) if cards else 0,
        "max_neighbors": int(max(cards)) if cards else 0,
        "mean_neighbors": _fmt(w.mean_neighbors, 2),
        "median_neighbors": _fmt(sorted(cards)[len(cards) // 2], 1) if cards else None,
        "pct_nonzero": _fmt(w.pct_nonzero, 3),
    }


def _island_note(w: Any, notes: List[str]) -> None:
    if w.islands:
        n = len(w.islands)
        notes.append(
            f"{n} feature(s) have NO neighbours under these weights (islands). They have no "
            "spatial lag, so their local statistic is undefined and they pull the global "
            "statistic toward zero. Try weights='knn' (every feature then has exactly k "
            "neighbours) or a larger distance_band if this matters.")


# --- connectedness: regionalization's precondition --------------------------------------

# The most areas a refusal lists by id. One mainland plus a few islands or exclaves is the usual
# split, and listing those few is what lets the next call select the mainland.
_LISTED_AREAS = 50


def _permutations(asked: Any, w: Any, notes: List[str]) -> int:
    """How many random reshufflings to compare with: what was asked for, within the time and the memory of a call."""
    perms = max(99, min(int(asked or 999), 99999))
    most = min(_RESHUFFLED_PAIRS // max(1, w.nonzero), _RESHUFFLED_NEIGHBOURS // max(1, w.max_neighbors))
    if perms <= max(99, most):
        return perms
    perms = max(99, most)
    notes.append(f"{perms:,} permutations instead of {int(asked or 999):,}: more would take too long on a layer with "
                 f"{w.nonzero:,} pairs of neighbours. The smallest p-value they can give is {1 / (perms + 1):.2g}")
    return perms


def _sparse_ml(kind: str, y: Any, x: Any, w: Any, names: List[str]) -> Any:
    """spreg's ML_Lag or ML_Error for a layer whose matrices of areas x areas would not fit (stage 383).

    It is the same likelihood over the same range, with the determinant of I - rho W from a sparse factorisation. The
    variance of rho (or lambda) is 1 / the curvature of the likelihood at its maximum, where spreg takes the trace of
    an inverted matrix. The result has the attributes of spreg's that ``spatial_regression`` reads.
    """
    import numpy as np
    from scipy import optimize, sparse, stats
    from scipy.sparse.linalg import splu

    n, y, x = len(y), np.ravel(y), np.column_stack([np.ones(len(y)), x])
    near, one = w.sparse.tocsc(), sparse.identity(len(y), format="csc")
    wy, wx = near @ y, near @ x if kind == "error" else np.zeros_like(x)

    def at(r: float) -> Tuple[Any, Any, Any]:
        """The coefficients for this rho or lambda, what they leave unexplained, and the X they were fitted to."""
        ys, xs = y - r * wy, x - r * wx
        b = np.linalg.lstsq(xs, ys, rcond=None)[0]
        return b, ys - xs @ b, xs

    def minus_log_likelihood(r: float) -> float:
        # Every row of I - r W is dominated by its diagonal, so the ordering for few entries needs no pivoting.
        lu = splu((one - r * near).tocsc(), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0,
                  options={"SymmetricMode": True})
        e = at(r)[1]
        return float(n / 2 * (np.log(2 * np.pi * (e @ e) / n) + 1) - np.log(np.abs(lu.U.diagonal())).sum())

    r = float(optimize.minimize_scalar(minus_log_likelihood, bounds=(-1.0, 1.0), method="bounded",
                                       options={"xatol": 1e-7}).x)
    least, step = minus_log_likelihood(r), min(1e-3, (1.0 - abs(r)) / 2)
    curve = (minus_log_likelihood(r - step) - 2 * least + minus_log_likelihood(r + step)) / step ** 2
    var_r = 1.0 / curve if curve > 0 else float("nan")
    b, e, xs = at(r)
    cov = (e @ e) / n * np.linalg.inv(xs.T @ xs)
    if kind == "lag":       # b depends on rho: b(rho) = b(0) - rho * (the coefficients of X for W y)
        slope = np.linalg.lstsq(x, wy, rcond=None)[0]
        cov = cov + var_r * np.outer(slope, slope)
    betas, errors = np.append(b, r), np.sqrt(np.append(np.diag(cov), var_r))
    z = betas / errors
    u = e if kind == "lag" else y - x @ b
    k = x.shape[1] + (kind == "lag")        # as spreg counts them
    return SimpleNamespace(
        name_x=["CONSTANT", *names], betas=betas, std_err=errors, z_stat=list(zip(z, 2 * stats.norm.sf(np.abs(z)))),
        u=u, predy=y - u, pr2=float(np.corrcoef(y, y - u)[0, 1] ** 2), logll=-least, aic=2 * k + 2 * least,
        schwarz=k * math.log(n) + 2 * least, **{"rho" if kind == "lag" else "lam": r})


def _regions(job: Dict[str, Any]) -> Dict[str, Any]:
    """The regions of *job*, made by ``analysis_regions_worker`` in a process that ends with the user's Stop."""
    folder = Path(tempfile.mkdtemp(prefix="regions_"))
    meth, areas = job["method"], len(job["neighbours"])
    other = ("" if meth == "ward" else "method='ward' groups touching areas by all the columns within seconds, or "
             ) + "select a part of the layer first"
    try:
        (folder / "job.json").write_text(json.dumps(job), encoding="utf-8")
        code, _out, err = fork_safe.run_watched(
            [sys.executable, "-I", str(_REGIONS_WORKER), str(folder)], _REGIONS_S,
            env={name: os.environ[name] for name in ("PATH", "LANG", "TMPDIR", "SYSTEMROOT") if name in os.environ})
        if code:
            raise TooLarge(f"{meth} broke off on these {areas:,} areas (exit {code}): "
                           f"{err.strip().splitlines()[-1][:300] if err.strip() else 'it gave no reason'}", other)
        done = json.loads((folder / "regions.json").read_text(encoding="utf-8"))
    except subprocess.TimeoutExpired:
        raise TooLarge(f"{meth} had not finished with these {areas:,} areas after {_REGIONS_S // 60} minutes", other)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if "missing" in done:
        raise ImportError(done["missing"])
    return done


def _connected_parts(neighbours: List[Any]) -> List[List[int]]:
    """The connected parts of a neighbour graph, largest first; an island is a part of one.

    ``neighbours[i]`` holds the indices of area *i*'s neighbours, the shape pygeoda's
    ``Weight.get_neighbors`` returns. Union-find rather than a walk, so an asymmetric list
    still yields the weakly connected parts.
    """
    parent = list(range(len(neighbours)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, nbrs in enumerate(neighbours):
        for j in nbrs:
            a, b = root(i), root(int(j))
            if a != b:
                parent[a] = b
    parts: Dict[int, List[int]] = {}
    for i in range(len(neighbours)):
        parts.setdefault(root(i), []).append(i)
    # sort is stable, so equal-sized parts keep the order of their first area
    return sorted(parts.values(), key=len, reverse=True)


def _id_column(frame: Any, explicit: Optional[str], analysed: List[str]) -> Optional[str]:
    """A column naming every area uniquely: what selecting a part by attribute needs.

    The readable label column wins when it is unique (a tract NAME is within one county, and is
    not across a state); otherwise the first text or integer column that is. Floats are skipped
    because a value that does not survive a trip through text cannot be matched, and so are the
    *analysed* columns: _prepare has coerced those to numbers, so "1,100" in the file is 1100
    here and select_by_attribute, which reads the file, would match none of them.
    """
    import pandas as pd

    types = pd.api.types
    geom = _geom_name(frame)
    for col in dict.fromkeys([_label_column(frame, explicit), *frame.columns]):
        if col is None or col == geom or col in analysed:
            continue
        values = frame[col]
        textual = types.is_string_dtype(values) or types.is_object_dtype(values)
        if not (textual or types.is_integer_dtype(values)) or values.isna().any():
            continue
        if values.astype(str).is_unique:
            return str(col)
    return None


def _disconnected(frame: Any, parts: List[List[int]], rule: str, queen_parts: Optional[int],
                  label_column: Optional[str], analysed: List[str], notes: List[str]) -> str:
    """The refusal for a contiguity graph in several parts: the parts, then the routes out."""
    sizes = [len(p) for p in parts]
    islands = sizes.count(1)
    if islands == len(sizes):
        shape = "every area is an island: no two of them share a border"
    else:
        shape = "sizes " + ", ".join(str(s) for s in sizes[:10]) + (", ..." if len(sizes) > 10
                                                                    else "")
        if islands:
            shape += (f"; {islands} of them {'is an island' if islands == 1 else 'are islands'}, "
                      "with no neighbour at all")
    message = (f"the {rule} contiguity graph splits these {len(frame)} areas into {len(parts)} "
               f"separate parts ({shape}). A region has to be one contiguous block, so no region "
               "can take areas from two parts, and no method or n_regions gets around that")

    routes: List[str] = []
    if rule == "rook" and queen_parts == 1:
        routes.append("weights='queen' joins this layer into one block (it also counts areas "
                      "that meet only at a corner); rerun with that.")
    elif rule == "rook" and queen_parts:
        routes.append(f"weights='queen' does not join it either ({queen_parts} parts).")
    extra: Dict[str, Any] = {}
    others = parts[1:]
    outside = [i for part in others for i in part]
    col = _id_column(frame, label_column, analysed)
    if col and len(outside) <= _LISTED_AREAS:
        ids = frame[col].tolist()
        extra = {"id_column": col, "outside_largest_part": [ids[i] for i in outside]}
        # The rest is only one block when there is one other part; selecting several at once
        # just hands back another split, so the route goes part by part.
        usable = sum(1 for part in others if len(part) >= _MIN_OBS)
        if not usable:
            rest = (f"the other {len(outside)} area(s) form {len(others)} part(s) too small to "
                    f"regionalize on their own (it takes {_MIN_OBS} areas), so keep them as "
                    "blocks of their own or leave them out")
        elif len(others) == 1:
            rest = (f"op='in' with the same list selects the other part ({len(outside)} areas), "
                    "which can be regionalized the same way")
        else:
            extra["smaller_parts"] = [[ids[i] for i in part] for part in others]
            rest = ("op='in' with one list from smaller_parts selects that part alone, and the "
                    f"{usable} with at least {_MIN_OBS} areas can be regionalized the same way")
        routes.append(
            f"To regionalize the largest part ({sizes[0]} areas) on its own, select it first: "
            f"select_by_attribute on the same file_id with column='{col}', op='not_in', "
            f"value=outside_largest_part, then regionalize that selection; {rest}.")
    elif col:
        routes.append(
            f"To regionalize one part at a time, select it first with select_by_attribute: "
            f"{len(outside)} areas lie outside the largest part, too many to list here, so "
            "select on a column that separates the parts (an island, county or district name).")
    else:
        routes.append("To regionalize one part at a time, select it first with "
                      "select_by_attribute; no column names every area uniquely, so the parts "
                      "cannot be listed for it here.")
    routes.append("If the parts are meant to touch (borders that miss by a sliver or a rounding "
                  "error, not real water or open land), the boundaries need snapping before any "
                  "contiguity rule counts them as neighbours.")
    return _bad(message, hint=" ".join(routes), components=len(parts),
                component_sizes=sizes[:20], islands=islands, **extra, notes=notes or None)


def _prepare(gdf: Any, columns: List[str], notes: List[str]) -> Tuple[Any, Optional[str]]:
    """Drop rows unusable for the analysis, BEFORE any weights get built.

    Returns ``(subset, error)``. Rows are dropped for a missing/non-numeric value in any of
    *columns* or for missing geometry. Building weights first and subsetting after is the
    subtle bug this exists to prevent: the W would still be indexed to the dropped rows.
    """
    frame = gdf.copy()
    for col in columns:
        series = _numeric_series(frame, col, notes)
        if series is None:
            return frame, col
        frame[col] = series
    geom = _geom_name(frame)
    before = len(frame)
    frame = frame[frame[geom].notna() & ~frame[geom].is_empty]
    frame = frame.dropna(subset=columns)
    dropped = before - len(frame)
    if dropped:
        notes.append(f"dropped {dropped} of {before} feature(s) with a missing value in "
                     f"{', '.join(columns)} or no geometry; the weights were built on the "
                     f"remaining {len(frame)}, which is the only correct order")
    return frame.reset_index(drop=True), None


def _too_few(frame: Any, notes: List[str]) -> Optional[str]:
    if len(frame) < _MIN_OBS:
        return _bad(f"only {len(frame)} usable feature(s); spatial statistics need at least "
                    f"{_MIN_OBS} to say anything about a pattern",
                    hint="aggregate to fewer, larger areas, or use a layer with more features",
                    usable_features=int(len(frame)), notes=notes or None)
    return None


# --- categorical map layers ----------------------------------------------------------

# GeoDa's cluster-map colours, sent WITH the layer as a legend. These colours MEAN something
# (High-High and hot spots red, Low-Low and cold spots blue, not significant grey), so they stay
# with the tool that assigned the classes. A class with no such meaning (a region, a generic
# category) is sent without a colour and drawn with the map client's palette (palette.ts).
_LISA_COLORS: Dict[str, List[int]] = {
    "High-High": [215, 25, 28, 200],
    "Low-Low": [44, 123, 182, 200],
    "Low-High": [171, 217, 233, 200],
    "High-Low": [253, 174, 97, 200],
    "Not significant": [222, 222, 222, 160],
    "Island (no neighbours)": [150, 150, 150, 120],
}
_HOTSPOT_COLORS: Dict[str, List[int]] = {
    "Hot spot (p < 0.01)": [178, 24, 43, 210],
    "Hot spot (p < 0.05)": [239, 138, 98, 200],
    "Cold spot (p < 0.05)": [146, 197, 222, 200],
    "Cold spot (p < 0.01)": [33, 102, 172, 210],
    "Not significant": [222, 222, 222, 160],
    "Island (no neighbours)": [150, 150, 150, 120],
}


def _legend(colors: Dict[str, List[int]], present: Any) -> List[Dict[str, Any]]:
    """Legend entries for the classes that ACTUALLY occur, in the dictionary's order.

    Listing absent classes would invite the answer to describe hot spots that are not on the
    map, so the legend is filtered to what was really assigned.
    """
    seen = {str(v) for v in present}
    return [{"label": label, "color": rgba} for label, rgba in colors.items() if label in seen]


def _categorical_layer(rec: Dict[str, Any], label: str, style_by: str, count: int,
                       legend: List[Dict[str, Any]], key: Optional[str] = None) -> Dict[str, Any]:
    """A ``map_layer`` whose classes are CATEGORIES, not a number to ramp.

    ``render="categories"`` matters: the client's choropleth ramp coerces the style column with
    Number(), so a categorical column like "High-High" becomes NaN for every feature and the
    layer renders in one flat colour — a map that looks fine and says nothing.
    """
    out = _map_layer(rec, label, "categories", style_by, count, key=key)
    out["legend"] = legend
    return out


# --- the tools -----------------------------------------------------------------------


def make_spatial_stats_tools(default_input_file_ids: Optional[List[str]] = None) -> List[Any]:
    """Build the spatial-statistics StructuredTools (libpysal / esda / spreg / pygeoda).

    ``default_input_file_ids`` is the conversation's attached file set, used only to
    auto-discover shapefile sidecars by basename exactly as the other analysis modules do.

    Weights are rebuilt from their PARAMETERS inside every tool rather than passed between
    calls as an object or a file. A saved weights matrix is indexed to the exact rows it was
    built from, so reusing one across calls that drop different missing values is a silent
    misalignment; rebuilding is cheap (queen contiguity on a few thousand polygons is
    milliseconds) and always consistent with the layer in hand.
    """
    from langchain_core.tools import StructuredTool

    attached = _index_attached(default_input_file_ids)

    def _open(ref, siblings=None, layer=None):
        return _open_vector(ref, siblings, attached, layer)

    def _input_key(ref, siblings=None):
        """What an input IS, as _open reads it: its content, never its file_id."""
        return input_content_key(ref, siblings, attached)

    def _load(file_id, siblings, columns, notes, layer=None):
        """Open, validate CRS, coerce the needed columns, drop unusable rows.

        Returns ``(frame, error_json)`` — ``error_json`` is already a finished tool response.
        """
        with _open(file_id, siblings, layer) as raw:
            gdf = _ensure_crs(raw, notes, "input layer")
        if len(gdf) == 0:
            return None, _bad("the input layer has no features")
        for col in columns:
            if col not in gdf.columns:
                cands = _numeric_columns(gdf)
                return None, _bad(
                    f"column {col!r} is not in the data",
                    hint="pick one of numeric_columns — spatial statistics need a number per area "
                         "(a rate, count, income, index...)",
                    numeric_columns=cands[:40], numeric_column_count=len(cands),
                    all_columns=_attribute_columns(gdf)[:60])
        frame, bad_col = _prepare(gdf, list(columns), notes)
        if bad_col:
            cands = _numeric_columns(gdf)
            return None, _bad(f"column {bad_col!r} is not numeric and could not be coerced",
                              hint="pick one of numeric_columns",
                              numeric_columns=cands[:40])
        err = _too_few(frame, notes)
        if err:
            return None, err
        return frame, None

    # --- 1. the weights matrix itself -------------------------------------------------

    def spatial_weights(file_id: str, weights: str = "queen", k: int = 6,
                        threshold_km: Optional[float] = None, transform: str = "r",
                        name: Optional[str] = None,
                        siblings: Optional[List[str]] = None) -> str:
        """Build a SPATIAL WEIGHTS matrix ("who is next to whom") and report its connectivity.

        The object every other spatial statistic depends on. Reports neighbour counts, islands
        and sparsity, and saves a GeoDa-compatible .gal/.gwt file. Run this first when a
        LISA/Moran result looks strange — the weights are usually why.
        """
        notes: List[str] = []
        try:
            with _open(file_id, siblings) as raw:
                gdf = _ensure_crs(raw, notes, "input layer")
            if len(gdf) == 0:
                return _bad("the input layer has no features")

            import numpy as np

            with _weights_for(gdf, weights, k, threshold_km, transform, notes) as w:
                diag = _weights_diagnostics(w)
                _island_note(w, notes)
                cards = np.asarray(list(w.cardinalities.values()))
                # A histogram beats min/max for spotting a broken matrix: "most features have 5-6
                # neighbours but 40 have 1" is the shape of a bad distance band.
                hist: Dict[str, int] = {}
                for value in sorted(set(cards.tolist())):
                    hist[str(int(value))] = int((cards == value).sum())
                if len(hist) > 20:
                    hist = dict(list(hist.items())[:20])
                    notes.append("neighbour histogram truncated to the 20 smallest counts")

                # .gal is the interchange format GeoDa itself reads, so the matrix built here can
                # be opened in the desktop app or fed to pygeoda later.
                from agent_runtime.file_store import create_output_file_from_path
                import libpysal

                suffix = "gwt" if weights in {"knn", "kernel"} else "gal"
                base = _stem(name, _source_stem(file_id), f"{weights}_weights")
                fname = artifact_name(base, suffix, source=_source_stem(file_id),
                                      default=f"{weights}_weights")
                tmpdir = Path(tempfile.mkdtemp(prefix="w_gal_"))
                try:
                    out_path = tmpdir / fname
                    handle = libpysal.io.open(str(out_path), "w")
                    handle.write(w)
                    handle.close()
                    rec = create_output_file_from_path(out_path, filename=fname)
                except Exception as write_exc:      # the diagnostics are the point, not the file
                    rec = None
                    notes.append(f"weights file not written ({type(write_exc).__name__}: "
                                 f"{write_exc}); the diagnostics below are complete")
                finally:
                    shutil.rmtree(tmpdir, ignore_errors=True)

            payload: Dict[str, Any] = {
                "ok": True, "weights": weights, "transform": transform,
                "k": int(k) if weights in {"knn", "kernel"} else None,
                "threshold_km": _fmt(threshold_km) if weights == "distance_band" else None,
                "connectivity": diag,
                "neighbor_count_histogram": hist,
                "interpretation": (
                    f"each feature has {diag['min_neighbors']}-{diag['max_neighbors']} neighbours "
                    f"(mean {diag['mean_neighbors']})"
                    + (f"; {diag['islands']} have NONE" if diag["islands"] else "; no islands")
                    + (f"; the graph falls into {diag['components']} separate parts"
                       if diag["components"] > 1 else "")),
            }
            if rec:
                payload.update({"file_id": rec["file_id"], "filename": rec.get("filename"),
                                "download_url": rec.get("download_url"), "weights_file": _asset(rec)})
            if notes:
                payload["notes"] = notes
            return _dumps(payload)
        except ImportError as exc:
            return _fail(exc, "libpysal is not installed in this deployment")
        except Exception as exc:
            return _fail(exc, _SIB)

    # --- 2. global autocorrelation: "is this pattern real?" ---------------------------

    def global_spatial_autocorrelation(file_id: str, column: str, weights: str = "queen",
                                      k: int = 6, threshold_km: Optional[float] = None,
                                      permutations: int = 999,
                                      siblings: Optional[List[str]] = None) -> str:
        """Test whether a variable is spatially CLUSTERED at all: Moran's I, Geary's C, Getis-Ord G.

        The first question to ask of any choropleth — is the pattern real, or could a random
        arrangement look like this? Returns each statistic with its expected value under spatial
        randomness, a pseudo p-value from `permutations` random reshufflings, and a plain-language
        verdict. Run this BEFORE local_moran_lisa: if nothing is globally significant, hunting
        local clusters is usually chasing noise.
        """
        notes: List[str] = []
        try:
            import esda

            frame, err = _load(file_id, siblings, [column], notes)
            if err:
                return err
            y = frame[column].to_numpy(dtype="float64")

            import warnings

            with _weights_for(frame, weights, k, threshold_km, "r", notes) as w:
                diag = _weights_diagnostics(w)
                _island_note(w, notes)
                perms = _permutations(permutations, w, notes)
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    moran = esda.Moran(y, w, permutations=perms)
                    geary = esda.Geary(y, w, permutations=perms)
                    try:
                        # Getis-Ord G is only defined for a non-negative variable (it is a ratio
                        # of weighted to total sums), so a z-score column would make it nonsense.
                        getis = esda.G(y, w, permutations=perms) if (y >= 0).all() else None
                    except Exception:
                        getis = None

            results: Dict[str, Any] = {
                "morans_i": {
                    "statistic": _fmt(moran.I), "expected": _fmt(moran.EI),
                    "z_score": _fmt(moran.z_sim, 3), "p_value": _fmt(moran.p_sim, 5),
                    "significance": _stars(float(moran.p_sim)),
                    "interpretation": _interpret_global("Moran's I", float(moran.I),
                                                        float(moran.EI), float(moran.p_sim)),
                },
                "gearys_c": {
                    "statistic": _fmt(geary.C), "expected": _fmt(geary.EC),
                    "z_score": _fmt(geary.z_sim, 3), "p_value": _fmt(geary.p_sim, 5),
                    "significance": _stars(float(geary.p_sim)),
                    "interpretation": _interpret_global("Geary's C", float(geary.C),
                                                        float(geary.EC), float(geary.p_sim)),
                },
            }
            if getis is not None:
                results["getis_ord_g"] = {
                    "statistic": _fmt(getis.G), "expected": _fmt(getis.EG),
                    "z_score": _fmt(getis.z_sim, 3), "p_value": _fmt(getis.p_sim, 5),
                    "significance": _stars(float(getis.p_sim)),
                    "interpretation": ("high values cluster together"
                                       if float(getis.G) > float(getis.EG)
                                       else "low values cluster together")
                    + (" (significant)" if float(getis.p_sim) < 0.05 else " (NOT significant)"),
                }
            else:
                notes.append("Getis-Ord G was skipped: it is only defined for a non-negative "
                             "variable, and this column has negative values")

            return _dumps({
                "ok": True, "column": column, "features_analyzed": int(len(frame)),
                "weights": weights, "transform": "r", "permutations": perms,
                "connectivity": diag,
                "results": results,
                "verdict": results["morans_i"]["interpretation"],
                "next_step": ("run local_moran_lisa to see WHERE the clusters are"
                              if float(moran.p_sim) < 0.05
                              else "the global pattern is not significant; local clusters may "
                                   "still exist but treat them cautiously"),
                "notes": notes or None,
            })
        except ImportError as exc:
            return _fail(exc, "esda/libpysal are not installed in this deployment")
        except Exception as exc:
            return _fail(exc, _SIB)

    # --- 3. LISA: "WHERE are the clusters?" -------------------------------------------

    def local_moran_lisa(file_id: str, column: str, weights: str = "queen", k: int = 6,
                         threshold_km: Optional[float] = None, permutations: int = 999,
                         significance: float = 0.05, name: Optional[str] = None,
                         label_column: Optional[str] = None,
                         siblings: Optional[List[str]] = None) -> str:
        """LISA cluster map (Local Moran's I) — WHERE the hot and cold spots are, on the map.

        Classifies every area as High-High (a hot spot: high value among high neighbours),
        Low-Low (a cold spot), High-Low / Low-High (spatial outliers — a high area surrounded by
        low ones), or Not significant. Returns the classified layer as a CATEGORICAL map layer
        with a legend, plus a CSV of the per-area statistic and p-value. This is GeoDa's cluster
        map, and the answer to "which neighborhoods are the hot spots".
        """
        notes: List[str] = []
        try:
            import esda
            import numpy as np

            frame, err = _load(file_id, siblings, [column], notes)
            if err:
                return err
            alpha = float(significance or 0.05)
            if not (0 < alpha < 1):
                return _bad(f"significance must be between 0 and 1, got {significance!r}")
            y = frame[column].to_numpy(dtype="float64")

            import warnings

            with _weights_for(frame, weights, k, threshold_km, "r", notes) as w:
                diag = _weights_diagnostics(w)
                _island_note(w, notes)
                island_idx = set(int(i) for i in w.islands)
                perms = _permutations(permutations, w, notes)
                with warnings.catch_warnings(), np.errstate(divide="ignore", invalid="ignore"):
                    warnings.simplefilter("ignore")
                    # The simulated values are not kept: areas x permutations of them, twice. They are needed for
                    # the z-score alone, and it is computed from their exact mean and variance instead. esda's `Is`
                    # has a factor of (n - 1) / n that its two moments do not have.
                    lisa = esda.Moran_Local(y, w, permutations=perms, seed=42, keep_simulations=False)
                    lisa_z = (lisa.Is * len(y) / (len(y) - 1) - lisa.EIc) / np.sqrt(lisa.VIc)

            # libpysal quadrant codes: 1=HH, 2=LH, 3=LL, 4=HL. Getting this mapping wrong swaps
            # the outliers for the clusters, which is why it is written out literally.
            quad = {1: "High-High", 2: "Low-High", 3: "Low-Low", 4: "High-Low"}
            p_sim = np.round(np.asarray(lisa.p_sim, dtype="float64"), 7)       # esda gives 32-bit numbers
            classes: List[str] = []
            for i in range(len(frame)):
                if i in island_idx:
                    classes.append("Island (no neighbours)")
                elif p_sim[i] < alpha:
                    classes.append(quad.get(int(lisa.q[i]), "Not significant"))
                else:
                    classes.append("Not significant")

            out = frame.copy()
            out["lisa_class"] = classes
            out["lisa_i"] = [_num(v) for v in np.asarray(lisa.Is, dtype="float64")]
            out["lisa_z"] = [_num(v) for v in np.asarray(lisa_z, dtype="float64")]
            out["lisa_p"] = [_num(v) for v in p_sim]
            out["lisa_quadrant"] = [int(q) for q in np.asarray(lisa.q)]

            counts: Dict[str, int] = {}
            for cls in classes:
                counts[cls] = counts.get(cls, 0) + 1

            # The permutation count and the significance level both move features between
            # classes, so both are in the key. The seed is fixed above.
            layer_key = content_key("lisa", column, input=_input_key(file_id, siblings),
                                    column=column, **_weights_key(weights, k, threshold_km),
                                    permutations=perms, significance=alpha)
            base = _stem(name, _source_stem(file_id), f"{column}_lisa")
            rec = _write_geojson(out, base, _source_stem(file_id), "lisa", key=layer_key)

            label_col = _label_column(out, label_column)
            csv_cols = [c for c in ([label_col] if label_col else []) +
                        [column, "lisa_class", "lisa_i", "lisa_z", "lisa_p"] if c in out.columns]
            csv_frame = out[csv_cols].copy()
            # Significant areas first: the answer needs to NAME the hot spots, and a CSV in
            # arbitrary feature order buries them among the not-significant majority.
            order = {"High-High": 0, "Low-Low": 1, "High-Low": 2, "Low-High": 3,
                     "Island (no neighbours)": 4, "Not significant": 5}
            csv_frame = csv_frame.assign(_o=[order.get(c, 9) for c in classes]) \
                .sort_values(["_o", "lisa_p"]).drop(columns=["_o"])
            csv_rec = _write_csv(csv_frame, base, _source_stem(file_id), "lisa")

            significant = sum(v for kls, v in counts.items()
                              if kls not in {"Not significant", "Island (no neighbours)"})
            top = csv_frame.head(10).to_dict(orient="records")
            return _dumps({
                "ok": True, "file_id": rec["file_id"], "filename": rec.get("filename"),
                "download_url": rec.get("download_url"),
                "column": column, "features_analyzed": int(len(frame)),
                "weights": weights, "permutations": perms, "significance_level": alpha,
                "connectivity": diag,
                "class_counts": counts,
                "significant_features": int(significant),
                "interpretation": (
                    f"{counts.get('High-High', 0)} hot-spot area(s) (High-High), "
                    f"{counts.get('Low-Low', 0)} cold-spot area(s) (Low-Low), "
                    f"{counts.get('High-Low', 0) + counts.get('Low-High', 0)} spatial outlier(s), "
                    f"out of {len(frame)} at p < {alpha}"),
                "top_features": top,
                "csv": _asset(csv_rec),
                "map_layer": _categorical_layer(rec, _label_for(name, rec) or f"{column} LISA",
                                                "lisa_class", int(len(out)),
                                                _legend(_LISA_COLORS, classes), key=layer_key),
                "notes": notes or None,
            })
        except ImportError as exc:
            return _fail(exc, "esda/libpysal are not installed in this deployment")
        except Exception as exc:
            return _fail(exc, _SIB)

    # --- 4. Getis-Ord Gi*: hot/cold spots by intensity --------------------------------

    def local_getis_ord(file_id: str, column: str, weights: str = "queen", k: int = 6,
                        threshold_km: Optional[float] = None, star: bool = True,
                        transform: Optional[str] = None,
                        permutations: int = 999, name: Optional[str] = None,
                        label_column: Optional[str] = None,
                        siblings: Optional[List[str]] = None) -> str:
        """Getis-Ord Gi* HOT SPOT / COLD SPOT map — clusters of high or low values by intensity.

        The other standard hot-spot statistic (ArcGIS's "Hotspot Analysis"). Where LISA
        distinguishes clusters from outliers, Gi* answers "is this a cluster of HIGH values or
        of LOW values", banded by confidence. `star=True` includes each area itself in its own
        neighbourhood (Gi*, the usual choice); False gives classic Gi. `transform` is the
        weights' standardisation: "B" (binary, the default and Getis and Ord's definition), "R"
        (row-standardised) only when that is asked for. Kernel weights keep their own values
        ("O") unless told otherwise. Returns a categorical map layer with a legend plus a CSV of
        z-scores and p-values.
        """
        notes: List[str] = []
        try:
            import esda
            import numpy as np

            frame, err = _load(file_id, siblings, [column], notes)
            if err:
                return err
            y = frame[column].to_numpy(dtype="float64")
            # Gi* as Getis and Ord define it weights every neighbour 1, the focal area included
            # (star). Row-standardising instead divides each area's sum by its own neighbour
            # count, which shrinks the z-scores of well-connected areas: on T09's 10x10 lattice it
            # gave 1 cell with z > 1.96 where the statistic gives 13. A kernel's weights ARE its
            # distance decay, so binary would discard them; it keeps its own ("O").
            kind = str(weights or "queen").strip().lower()
            tr = str(transform or ("o" if kind == "kernel" else "b")).strip().lower()
            if tr not in _TRANSFORMS:
                return _fail(ValueError(f"unsupported transform {transform!r}; use B (binary, "
                                        f"the default), R (row-standardised) or "
                                        f"{'/'.join(t.upper() for t in _TRANSFORMS[2:])}"), _SIB)

            import warnings

            with _weights_for(frame, weights, k, threshold_km, tr, notes) as w:
                diag = _weights_diagnostics(w)
                _island_note(w, notes)
                island_idx = set(int(i) for i in w.islands)
                perms = _permutations(permutations, w, notes)
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    # n_jobs=1, explicitly: G_Local is the one esda call here that defaults to -1,
                    # a joblib/loky pool of one fresh interpreter per core, each forked from the
                    # agent process. Below about 10,000 areas that pool saves a fraction of a
                    # second at best, and the seeded result is identical either way. The cost on
                    # larger layers: docs/agent-architecture-changes.md, Stage 26.
                    # The transform goes to G_Local too: it re-applies its own, which is "R"
                    # unless told otherwise, whatever the W arrived with.
                    g = esda.G_Local(y, w, transform=tr.upper(), permutations=perms,
                                     star=bool(star), seed=42, n_jobs=1, keep_simulations=False)

            z = np.asarray(g.Zs, dtype="float64")
            p = np.round(np.asarray(g.p_sim, dtype="float64"), 7)      # 0.01 is not below 0.01
            classes: List[str] = []
            for i in range(len(frame)):
                if i in island_idx:
                    classes.append("Island (no neighbours)")
                    continue
                # The z-score's SIGN says hot or cold; the p-value says whether to believe it.
                if p[i] < 0.01:
                    classes.append("Hot spot (p < 0.01)" if z[i] > 0 else "Cold spot (p < 0.01)")
                elif p[i] < 0.05:
                    classes.append("Hot spot (p < 0.05)" if z[i] > 0 else "Cold spot (p < 0.05)")
                else:
                    classes.append("Not significant")

            out = frame.copy()
            out["hotspot_class"] = classes
            out["gi_z"] = [_num(v) for v in z]
            out["gi_p"] = [_num(v) for v in p]

            counts: Dict[str, int] = {}
            for cls in classes:
                counts[cls] = counts.get(cls, 0) + 1

            stat_name = "Gi*" if star else "Gi"
            layer_key = content_key("gistar" if star else "gi", column,
                                    input=_input_key(file_id, siblings), column=column,
                                    **_weights_key(weights, k, threshold_km), star=bool(star),
                                    transform=tr, permutations=perms)
            base = _stem(name, _source_stem(file_id), f"{column}_hotspots")
            rec = _write_geojson(out, base, _source_stem(file_id), "hotspots", key=layer_key)

            label_col = _label_column(out, label_column)
            csv_cols = [c for c in ([label_col] if label_col else []) +
                        [column, "hotspot_class", "gi_z", "gi_p"] if c in out.columns]
            csv_frame = out[csv_cols].copy().sort_values("gi_z", ascending=False)
            csv_rec = _write_csv(csv_frame, base, _source_stem(file_id), "hotspots")

            hot = sum(v for kls, v in counts.items() if kls.startswith("Hot"))
            cold = sum(v for kls, v in counts.items() if kls.startswith("Cold"))
            # The classes above come from the permutation p-values. "How many cells have
            # z > 1.96" is the other common reading (ArcGIS bands by z), and counting it from
            # the ten hottest rows below is wrong as soon as more than ten pass.
            zf = z[np.isfinite(z)]
            z_counts = {**{f"z > {t}": int(np.sum(zf > t)) for t in (1.645, 1.96, 2.576)},
                        **{f"z < -{t}": int(np.sum(zf < -t)) for t in (1.645, 1.96, 2.576)}}
            return _dumps({
                "ok": True, "file_id": rec["file_id"], "filename": rec.get("filename"),
                "download_url": rec.get("download_url"),
                "column": column, "statistic": stat_name,
                "features_analyzed": int(len(frame)), "weights": weights,
                "transform": tr.upper(), "transform_meaning": _TRANSFORM_MEANING.get(tr, tr),
                "permutations": perms,
                "connectivity": diag, "class_counts": counts, "z_counts": z_counts,
                "interpretation": (
                    f"{hot} hot-spot area(s) (clusters of HIGH {column}) and {cold} cold-spot "
                    f"area(s) (clusters of LOW {column}) out of {len(frame)} at permutation "
                    f"p < 0.05, by {stat_name} with {_TRANSFORM_MEANING.get(tr, tr)} {kind} "
                    f"weights. By z-score: {z_counts['z > 1.96']} area(s) with z > 1.96 and "
                    f"{z_counts['z < -1.96']} with z < -1.96 (z_counts has the other bands)"),
                "hottest": csv_frame.head(10).to_dict(orient="records"),
                "coldest": csv_frame.tail(10).to_dict(orient="records")[::-1],
                "csv": _asset(csv_rec),
                "map_layer": _categorical_layer(rec,
                                                _label_for(name, rec) or f"{column} {stat_name}",
                                                "hotspot_class", int(len(out)),
                                                _legend(_HOTSPOT_COLORS, classes), key=layer_key),
                "notes": notes or None,
            })
        except ImportError as exc:
            return _fail(exc, "esda/libpysal are not installed in this deployment")
        except Exception as exc:
            return _fail(exc, _SIB)

    # --- 5. the Moran scatterplot -----------------------------------------------------

    def moran_scatterplot(file_id: str, column: str, weights: str = "queen", k: int = 6,
                          threshold_km: Optional[float] = None, permutations: int = 999,
                          annotate: bool = True, name: Optional[str] = None,
                          siblings: Optional[List[str]] = None) -> str:
        """The MORAN SCATTERPLOT as a PNG: each area's value against its neighbours' average.

        GeoDa's signature plot. The regression slope IS Moran's I, and the four quadrants are the
        LISA classes, so it shows the strength of the pattern and the individual outliers in one
        picture. Returns a downloadable PNG plus the statistic. Use it to SHOW a result that
        global_spatial_autocorrelation states numerically.
        """
        notes: List[str] = []
        try:
            import esda
            import numpy as np
            from libpysal.weights import lag_spatial

            frame, err = _load(file_id, siblings, [column], notes)
            if err:
                return err
            y = frame[column].to_numpy(dtype="float64")

            import warnings

            with _weights_for(frame, weights, k, threshold_km, "r", notes) as w:
                _island_note(w, notes)
                perms = _permutations(permutations, w, notes)
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    moran = esda.Moran(y, w, permutations=perms)
                    std = (y - y.mean()) / (y.std() or 1.0)
                    lag = np.asarray(lag_spatial(w, std), dtype="float64")

            import matplotlib
            matplotlib.use("Agg")            # headless: no display in the runtime
            import matplotlib.pyplot as plt
            from agent_runtime.file_store import create_output_file_from_path

            # Quadrant colours match the LISA cluster map's, so the plot and the map read as one
            # analysis rather than two unrelated pictures.
            colors = np.where((std > 0) & (lag > 0), "#d7191c",
                     np.where((std < 0) & (lag < 0), "#2c7bb6",
                     np.where((std > 0) & (lag < 0), "#fdae61", "#abd9e9")))
            fig, ax = plt.subplots(figsize=(7, 7))
            ax.scatter(std, lag, c=colors, s=28, edgecolor="#33333355", linewidth=0.5, zorder=3)
            ax.axhline(0, color="#888888", linewidth=0.8, zorder=1)
            ax.axvline(0, color="#888888", linewidth=0.8, zorder=1)
            grid = np.linspace(float(std.min()), float(std.max()), 50)
            ax.plot(grid, float(moran.I) * grid, color="#111111", linewidth=1.6, zorder=4)
            if annotate:
                # Anchor the quadrant labels to the AXIS CORNERS, not to the data's own extent:
                # keyed off max() alone they landed inside the point cloud on a skewed
                # distribution (observed "Low-Low" printed across its own points).
                x_lo, x_hi = ax.get_xlim()
                y_lo, y_hi = ax.get_ylim()
                pad_x, pad_y = (x_hi - x_lo) * 0.04, (y_hi - y_lo) * 0.04
                for label, xx, yy, ha, va, col in (
                        ("High-High", x_hi - pad_x, y_hi - pad_y, "right", "top", "#d7191c"),
                        ("Low-High", x_lo + pad_x, y_hi - pad_y, "left", "top", "#4a9fc4"),
                        ("Low-Low", x_lo + pad_x, y_lo + pad_y, "left", "bottom", "#2c7bb6"),
                        ("High-Low", x_hi - pad_x, y_lo + pad_y, "right", "bottom", "#e08214")):
                    # Under strong autocorrelation the fit line runs corner to corner, straight
                    # through two of these labels, so each gets a backing box to stay legible.
                    ax.text(xx, yy, label, color=col, fontsize=9, fontweight="bold",
                            ha=ha, va=va, zorder=5,
                            bbox=dict(boxstyle="round,pad=0.25", facecolor="white",
                                      edgecolor="none", alpha=0.75))
            ax.set_xlabel(f"{column} (standardised)")
            ax.set_ylabel(f"spatial lag of {column} (neighbours' average)")
            ax.set_title(f"Moran scatterplot — {column}\nMoran's I = {_fmt(moran.I)} "
                         f"(the line's slope), p = {_fmt(moran.p_sim, 5)} "
                         f"from {perms} permutations")
            fig.tight_layout()

            base = _stem(name, _source_stem(file_id), f"{column}_moran_scatter")
            png_dir = Path(tempfile.mkdtemp(prefix="moran_png_"))
            try:
                png_name = artifact_name(base, "png", source=_source_stem(file_id),
                                         default="moran_scatterplot")
                png_path = png_dir / png_name
                fig.savefig(png_path, dpi=150)
                plt.close(fig)
                rec = create_output_file_from_path(png_path, filename=png_name)
            finally:
                shutil.rmtree(png_dir, ignore_errors=True)

            return _dumps({
                "ok": True, "file_id": rec["file_id"], "filename": rec.get("filename"),
                "download_url": rec.get("download_url"), "plot": _asset(rec),
                "column": column, "features_analyzed": int(len(frame)), "weights": weights,
                "morans_i": _fmt(moran.I), "p_value": _fmt(moran.p_sim, 5),
                "significance": _stars(float(moran.p_sim)),
                "interpretation": _interpret_global("Moran's I", float(moran.I), float(moran.EI),
                                                    float(moran.p_sim)),
                "notes": notes or None,
            })
        except ImportError as exc:
            return _fail(exc, "esda/libpysal/matplotlib are not installed in this deployment")
        except Exception as exc:
            return _fail(exc, _SIB)

    # --- 6. spatial regression --------------------------------------------------------

    def spatial_regression(file_id: str, y_column: str, x_columns: List[str],
                           model: str = "auto", weights: str = "queen", k: int = 6,
                           threshold_km: Optional[float] = None, name: Optional[str] = None,
                           siblings: Optional[List[str]] = None) -> str:
        """SPATIAL REGRESSION: does X explain Y once neighbouring areas' dependence is accounted for?

        Plain OLS on areal data is usually wrong — neighbours resemble each other, so residuals
        are correlated and the standard errors lie. This fits OLS WITH spatial diagnostics
        (Lagrange Multiplier tests) and, with `model="auto"`, follows the standard decision rule
        to refit as a spatial LAG model (spillover: the neighbours' Y affects mine) or a spatial
        ERROR model (a shared unobserved factor). `model` can also be "ols", "lag" or "error"
        explicitly. Returns the coefficient table, fit statistics, the diagnostics behind the
        choice, and a map layer of the residuals so remaining structure is visible.
        """
        notes: List[str] = []
        try:
            import numpy as np
            import spreg

            xs = [str(c) for c in (x_columns or []) if str(c).strip()]
            if not xs:
                return _bad("x_columns is empty — name at least one explanatory column",
                            hint="x_columns is a list, e.g. ['median_income', 'pct_renter']")
            if y_column in xs:
                return _bad(f"y_column {y_column!r} also appears in x_columns",
                            hint="the dependent variable cannot explain itself")
            want = str(model or "auto").strip().lower()
            if want not in {"auto", "ols", "lag", "error"}:
                return _bad(f"unsupported model {want!r}", hint="use auto|ols|lag|error")

            frame, err = _load(file_id, siblings, [y_column] + xs, notes)
            if err:
                return err
            if len(frame) <= len(xs) + 2:
                return _bad(f"{len(frame)} usable feature(s) is too few to fit {len(xs)} "
                            "explanatory variable(s)",
                            hint="use fewer x_columns or a layer with more features")

            Y = frame[[y_column]].to_numpy(dtype="float64")
            X = frame[xs].to_numpy(dtype="float64")
            # A constant column has no variance to explain anything with and makes X singular.
            flat = [c for c in xs if float(np.nanstd(frame[c].to_numpy(dtype="float64"))) == 0.0]
            if flat:
                return _bad(f"column(s) {flat} are constant across every feature",
                            hint="a variable with no variation cannot explain anything; drop it")

            import warnings

            with _weights_for(frame, weights, k, threshold_km, "r", notes) as w:
                diag = _weights_diagnostics(w)
                _island_note(w, notes)
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    ols = spreg.OLS(Y, X, w=w, spat_diag=True, moran=True,
                                    name_y=y_column, name_x=list(xs), name_w=weights,
                                    name_ds=str(Path(str(_source_stem(file_id) or "layer")).name))

                    lm_lag_p = float(ols.lm_lag[1])
                    lm_err_p = float(ols.lm_error[1])
                    rlm_lag_p = float(ols.rlm_lag[1])
                    rlm_err_p = float(ols.rlm_error[1])
                    # Anselin's specification-search rule: consult the ROBUST LM tests, which are
                    # each adjusted for the other form of dependence, and take the smaller p-value
                    # only when the plain test also flagged something.
                    if want == "auto":
                        if min(lm_lag_p, lm_err_p) >= 0.05:
                            chosen, why = "ols", ("neither LM test is significant, so OLS is "
                                                  "adequate — no spatial dependence to model")
                        elif rlm_lag_p < rlm_err_p:
                            chosen, why = "lag", (f"robust LM-lag (p = {_fmt(rlm_lag_p, 5)}) beats "
                                                  f"robust LM-error (p = {_fmt(rlm_err_p, 5)}), "
                                                  "pointing to a spillover process")
                        else:
                            chosen, why = "error", (f"robust LM-error (p = {_fmt(rlm_err_p, 5)}) "
                                                    f"beats robust LM-lag (p = {_fmt(rlm_lag_p, 5)}"
                                                    "), pointing to a shared unobserved factor")
                    else:
                        chosen, why = want, f"model={want} was requested explicitly"

                    fitted: Any = ols
                    if chosen != "ols" and len(frame) > _DENSE_ML_AREAS:
                        fitted = _sparse_ml(chosen, Y, X, w, xs)
                        notes.append(
                            f"spreg's own fit needs matrices of {len(frame):,} x {len(frame):,} numbers, so the same "
                            "likelihood was maximised with sparse matrices. The standard error of the spatial "
                            "coefficient is from the curvature of the likelihood at its maximum")
                    elif chosen == "lag":
                        fitted = spreg.ML_Lag(Y, X, w=w, name_y=y_column, name_x=list(xs),
                                              name_w=weights)
                    elif chosen == "error":
                        fitted = spreg.ML_Error(Y, X, w=w, name_y=y_column, name_x=list(xs),
                                                name_w=weights)

            def _coefficients(mod: Any) -> List[Dict[str, Any]]:
                """The coefficient table. The spatial parameter is the last of `betas`, under a name that says what
                it is: spreg 1.9 calls it 'W_<y>' or 'lambda', and an older one gives it no name."""
                betas = np.asarray(mod.betas, dtype="float64").flatten()
                stats = list(getattr(mod, "z_stat", None) or getattr(mod, "t_stat", None) or [])
                errs = np.asarray(getattr(mod, "std_err", []), dtype="float64").flatten()
                names = list(getattr(mod, "name_x", []) or [])
                if chosen != "ols":
                    names = names[:len(betas) - 1] + [
                        f"W_{y_column} (rho, spatial lag)" if chosen == "lag" else "lambda (spatial error)"]
                rows: List[Dict[str, Any]] = []
                for i, beta in enumerate(betas):
                    stat = stats[i] if i < len(stats) else (None, None)
                    rows.append({
                        "variable": names[i] if i < len(names) else f"beta_{i}",
                        "coefficient": _fmt(beta, 5),
                        "std_error": _fmt(errs[i], 5) if i < len(errs) else None,
                        "statistic": _fmt(stat[0], 3) if stat and stat[0] is not None else None,
                        "p_value": _fmt(stat[1], 5) if stat and stat[1] is not None else None,
                        "significant_at_05": (bool(stat[1] < 0.05)
                                              if stat and stat[1] is not None else None),
                    })
                return rows

            coefs = _coefficients(fitted)
            fit: Dict[str, Any] = {
                "n": int(len(frame)), "k": len(xs),
                "r_squared": _fmt(getattr(fitted, "r2", None)),
                "pseudo_r_squared": _fmt(getattr(fitted, "pr2", None)),
                "log_likelihood": _fmt(getattr(fitted, "logll", None), 3),
                "aic": _fmt(getattr(fitted, "aic", None), 3),
                "schwarz": _fmt(getattr(fitted, "schwarz", None), 3),
            }
            if chosen == "lag":
                fit["rho_spatial_lag"] = _fmt(np.asarray(
                    getattr(fitted, "rho", np.nan), dtype="float64").flatten()[0], 5)
            if chosen == "error":
                fit["lambda_spatial_error"] = _fmt(np.asarray(
                    getattr(fitted, "lam", np.nan), dtype="float64").flatten()[0], 5)

            diagnostics = {
                "moran_residuals": {"statistic": _fmt(ols.moran_res[0]),
                                    "z_score": _fmt(ols.moran_res[1], 3),
                                    "p_value": _fmt(ols.moran_res[2], 5)}
                if getattr(ols, "moran_res", None) else None,
                "lm_lag": {"statistic": _fmt(ols.lm_lag[0], 3), "p_value": _fmt(lm_lag_p, 5)},
                "lm_error": {"statistic": _fmt(ols.lm_error[0], 3), "p_value": _fmt(lm_err_p, 5)},
                "robust_lm_lag": {"statistic": _fmt(ols.rlm_lag[0], 3),
                                  "p_value": _fmt(rlm_lag_p, 5)},
                "robust_lm_error": {"statistic": _fmt(ols.rlm_error[0], 3),
                                    "p_value": _fmt(rlm_err_p, 5)},
                "lm_sarma": {"statistic": _fmt(ols.lm_sarma[0], 3),
                             "p_value": _fmt(ols.lm_sarma[1], 5)},
                "jarque_bera_normality": ({"statistic": _fmt(ols.jarque_bera["jb"], 3),
                                           "p_value": _fmt(ols.jarque_bera["pvalue"], 5)}
                                          if getattr(ols, "jarque_bera", None) else None),
                "koenker_bassett_heteroskedasticity": (
                    {"statistic": _fmt(ols.koenker_bassett["kb"], 3),
                     "p_value": _fmt(ols.koenker_bassett["pvalue"], 5)}
                    if getattr(ols, "koenker_bassett", None) else None),
            }

            # The residual map is the honest check on the whole exercise: structure still visible
            # here means the model has not captured the geography, whatever the p-values say.
            out = frame.copy()
            resid = np.asarray(fitted.u, dtype="float64").flatten()
            out["residual"] = [_num(v) for v in resid]
            out["fitted"] = [_num(v) for v in
                             np.asarray(fitted.predy, dtype="float64").flatten()]
            # The model that RAN, not the one requested: 'auto' that chose lag fits the same
            # model as asking for lag. The explanatory columns are sorted, because the order the
            # model lists them in changes no residual.
            layer_key = content_key("regression", chosen, input=_input_key(file_id, siblings),
                                    y_column=y_column, x_columns=sorted(xs), model=chosen,
                                    **_weights_key(weights, k, threshold_km))
            base = _stem(name, _source_stem(file_id), f"{y_column}_{chosen}_residuals")
            rec = _write_geojson(out, base, _source_stem(file_id), "residuals", key=layer_key)
            import pandas as pd

            csv_rec = _write_csv(pd.DataFrame(coefs), base, _source_stem(file_id), "coefficients")

            model_label = {"ols": "OLS (no spatial term)",
                           "lag": "spatial lag (maximum likelihood)",
                           "error": "spatial error (maximum likelihood)"}[chosen]
            return _dumps({
                "ok": True, "file_id": rec["file_id"], "filename": rec.get("filename"),
                "download_url": rec.get("download_url"),
                "model": chosen, "model_label": model_label, "model_choice_reason": why,
                "requested_model": want,
                "y_column": y_column, "x_columns": xs, "weights": weights,
                "connectivity": diag,
                "coefficients": coefs, "fit": fit, "diagnostics": diagnostics,
                "interpretation": (
                    f"{model_label} on {len(frame)} areas. "
                    + ", ".join(f"{r['variable']} = {r['coefficient']}"
                                + (" (significant)" if r["significant_at_05"] else " (n.s.)")
                                for r in coefs if r["variable"] != "CONSTANT")),
                "coefficients_csv": _asset(csv_rec),
                "map_layer": _map_layer(rec, (_label_for(name, rec)
                                              or f"{y_column} {chosen} residuals"),
                                        "choropleth", "residual", int(len(out)), key=layer_key),
                "notes": notes or None,
            })
        except ImportError as exc:
            return _fail(exc, "spreg/libpysal are not installed in this deployment")
        except Exception as exc:
            return _fail(exc, _SIB)

    # --- 7. regionalization (GeoDa / libgeoda) ----------------------------------------

    # GeoDa's own regionalization algorithms, and Ward's clustering from scikit-learn for layers that
    # they are too large for. Each takes a target region count except max-p, which DERIVES the count
    # from a minimum-size constraint instead.
    _METHODS = ("auto", "skater", "redcap", "azp", "schc", "maxp", "ward")
    # Regions are nominal, so a sequential ramp would imply that region 7 is "more" than region
    # 2. They are drawn with the map client's qualitative palette (map-ui-prototype palette.ts):
    # the layer sends region names only, no colours.

    def regionalize(file_id: str, columns: List[str], n_regions: int = 5,
                    method: str = "auto", bound_column: Optional[str] = None,
                    min_bound: Optional[float] = None, weights: str = "queen",
                    name: Optional[str] = None, label_column: Optional[str] = None,
                    siblings: Optional[List[str]] = None) -> str:
        """REGIONALIZATION — group areas into CONTIGUOUS regions that are similar on several
        variables (GeoDa's SKATER / REDCAP / AZP / SCHC / max-p, or Ward's clustering).

        Ordinary clustering (k-means, DBSCAN) ignores geography and returns scattered groups.
        These algorithms require every region to be a connected block on the map, which is what
        makes the output usable as districts, market areas, service zones or strata. `columns` is
        the list of variables to be similar on; `n_regions` is how many you want. `method="auto"`
        is SKATER, or Ward's clustering on a layer of more than 10,000 areas. `method="maxp"`
        instead finds as many regions as possible subject to each holding at least `min_bound` of
        `bound_column` (e.g. 50,000 people per region) — there `n_regions` is ignored. Returns the
        regions as a categorical map layer plus a per-region summary CSV. A layer whose
        contiguity graph falls into separate parts is refused before any algorithm runs, with the
        parts listed by `label_column` when that names each area uniquely.
        """
        notes: List[str] = []
        try:
            import numpy as np
            import pandas as pd

            cols = [str(c) for c in (columns or []) if str(c).strip()]
            if not cols:
                return _bad("columns is empty — name the variable(s) the regions should be "
                            "similar on",
                            hint="columns is a list, e.g. ['median_income', 'pct_college']")
            meth = str(method or "auto").strip().lower()
            if meth not in _METHODS:
                return _bad(f"unsupported method {meth!r}", hint=f"use one of {list(_METHODS)}")
            if meth == "maxp":
                if not bound_column or min_bound is None:
                    return _bad("method='maxp' needs bound_column and min_bound",
                                hint="e.g. bound_column='population', min_bound=50000 — max-p "
                                     "derives the region COUNT from that constraint, so pick "
                                     "another method if you want a specific n_regions")
                # Dedupe, order-preserving: the bound column is USUALLY also a clustering
                # variable ("regions similar in population, each with >=1,000,000 people").
                needed = list(dict.fromkeys(cols + [str(bound_column)]))
            else:
                needed = list(dict.fromkeys(cols))

            frame, err = _load(file_id, siblings, needed, notes)
            if err:
                return err

            types = {str(t) for t in frame.geom_type.dropna().unique()}
            if types and not (types & {"Polygon", "MultiPolygon"}):
                return _bad(f"regionalization needs POLYGONS, but this layer is "
                            f"{'/'.join(sorted(types))}",
                            hint="contiguity is undefined for points — aggregate the points into "
                                 "areas first (count_points_in_areas / aggregate_to_grid), then "
                                 "regionalize the areas")

            target = int(n_regions or 5)
            if meth != "maxp":
                if target < 2:
                    return _bad(f"n_regions must be at least 2, got {n_regions!r}")
                if target >= len(frame):
                    return _bad(f"n_regions ({target}) must be fewer than the {len(frame)} areas "
                                "being grouped",
                                hint=f"try n_regions between 2 and {max(2, len(frame) // 2)}")
            if meth == "auto":
                meth = "skater" if len(frame) <= _PAIRWISE_AREAS else "ward"
                if meth == "ward":
                    notes.append(f"Ward's clustering ran: SKATER compares every pair of areas, and {len(frame):,} are "
                                 "too many for that")
            elif meth in _PAIRWISE and len(frame) > _PAIRWISE_AREAS:
                return _bad(f"{meth} compares every pair of areas. For these {len(frame):,} that takes about "
                            f"{12 * len(frame) ** 2 / 1e9:.1f} GB of memory, so it runs on at most {_PAIRWISE_AREAS:,}",
                            hint="method='ward' also makes contiguous regions that are similar on all the columns, "
                                 "on a layer of any size; or select a part of the layer first")

            def touching(which: str) -> List[List[int]]:
                with _weights_for(frame, which, 6, None, "b", notes) as w:
                    return [sorted(int(j) for j in w.neighbors[i]) for i in range(len(frame))]

            rule = weights if weights in _CONTIGUITY else "queen"
            near = touching(rule)
            if weights not in {"queen", "rook"}:
                notes.append(f"weights={weights!r} is not a contiguity rule; regionalization "
                             "requires contiguity, so queen was used instead")

            # Count the parts BEFORE any algorithm runs. pygeoda does not refuse a contiguity
            # graph that falls into more than one connected part. Measured on 0.1.3, on macOS
            # and on Linux with the deployed versions alike: skater, redcap and schc SEGFAULT,
            # and azp and max-p can spin on one core and never return. That held for every
            # n_regions tried, including n_regions at or above the number of parts, so no region
            # count is safe. An island is a part of one.
            parts = _connected_parts(near)
            if len(parts) > 1:
                queen_parts = len(_connected_parts(touching("queen"))) if rule == "rook" else None
                return _disconnected(frame, parts, rule, queen_parts, label_column, needed, notes)
            # max-p spins the same way on a CONNECTED layer when no region can reach the bound,
            # and on one block that is exactly when the whole layer holds less than min_bound.
            if meth == "maxp":
                total = float(frame[str(bound_column)].sum())
                if total < float(min_bound):
                    return _bad(f"min_bound={_fmt(min_bound)} is more {bound_column} than the "
                                f"whole layer holds ({_fmt(total)}), so not even one region can "
                                "reach it",
                                hint=f"lower min_bound to at most {_fmt(total)}, or pick another "
                                     "method and give n_regions instead",
                                bound_total=_fmt(total), notes=notes or None)

            def numbers(column: str) -> List[float]:
                return frame[column].astype(float).tolist()

            made = _regions({"method": meth, "regions": target, "neighbours": near,
                             "columns": [numbers(c) for c in cols],
                             "bound": numbers(str(bound_column)) if meth == "maxp" else None,
                             "min_bound": float(min_bound) if meth == "maxp" else None})
            clusters = made["clusters"]
            if not clusters or len(clusters) != len(frame):
                return _bad(f"{meth} returned {len(clusters)} labels for {len(frame)} areas",
                            hint="the contiguity graph was checked as connected, so this is "
                                 "unexpected; run spatial_weights to inspect it")
            found = sorted({int(c) for c in clusters})
            if len(found) < 2:
                return _bad(f"{meth} could not form more than one region",
                            hint=("relax min_bound — it may exceed what any single region can "
                                  "reach" if meth == "maxp" else
                                  "the contiguity graph may be too sparse; check spatial_weights"),
                            notes=notes or None)

            out = frame.copy()
            # A region id is a LABEL, not a quantity: keep it as text so nothing downstream
            # averages it, and so the categorical legend keys on it directly.
            out["region"] = [f"Region {int(c)}" for c in clusters]
            out["region_id"] = [int(c) for c in clusters]

            summary_rows: List[Dict[str, Any]] = []
            for region in found:
                mask = np.asarray([int(c) == region for c in clusters])
                row: Dict[str, Any] = {"region": f"Region {region}",
                                       "areas": int(mask.sum())}
                for col in cols:
                    values = frame.loc[mask, col].to_numpy(dtype="float64")
                    row[f"mean_{col}"] = _fmt(values.mean())
                    row[f"min_{col}"] = _fmt(values.min())
                    row[f"max_{col}"] = _fmt(values.max())
                if meth == "maxp" and bound_column:
                    row[f"total_{bound_column}"] = _fmt(
                        frame.loc[mask, str(bound_column)].to_numpy(dtype="float64").sum(), 2)
                summary_rows.append(row)

            # Only what this method reads: max-p derives the region count from its bound, and
            # every other method takes n_regions and ignores the bound. The weights are the
            # contiguity rule actually used, since anything but rook ran as queen above. The
            # variables are sorted: the order they are listed in is wording.
            layer_key = content_key("regions", meth, input=_input_key(file_id, siblings),
                                    columns=sorted(cols), method=meth,
                                    n_regions=None if meth == "maxp" else target,
                                    bound_column=str(bound_column) if meth == "maxp" else None,
                                    min_bound=float(min_bound) if meth == "maxp" else None,
                                    weights=weights if weights in {"queen", "rook"} else "queen")
            base = _stem(name, _source_stem(file_id), f"{meth}_regions")
            rec = _write_geojson(out, base, _source_stem(file_id), "regions", key=layer_key)
            csv_rec = _write_csv(pd.DataFrame(summary_rows), base, _source_stem(file_id),
                                 "region_summary")

            region_names = [f"Region {r}" for r in found]
            ratio = _fmt(made["ratio"], 4)
            sizes = [int(r["areas"]) for r in summary_rows]
            return _dumps({
                "ok": True, "file_id": rec["file_id"], "filename": rec.get("filename"),
                "download_url": rec.get("download_url"),
                "method": meth, "engine": ("scikit-learn (Ward's clustering of touching areas)" if meth == "ward"
                                           else "pygeoda (GeoDa/libgeoda)"),
                "columns": cols, "regions_found": len(found),
                "requested_regions": None if meth == "maxp" else target,
                "features_analyzed": int(len(frame)),
                "bound_column": bound_column if meth == "maxp" else None,
                "min_bound": _fmt(min_bound) if meth == "maxp" else None,
                "between_to_total_sum_of_squares": ratio,
                "region_sizes": {f"Region {r}": s for r, s in zip(found, sizes)},
                "interpretation": (
                    f"{len(found)} contiguous region(s) from {len(frame)} areas by {meth}, "
                    f"grouped on {', '.join(cols)}; region sizes range from {min(sizes)} to "
                    f"{max(sizes)} areas"
                    + (f". {ratio} of the total variance is between regions rather than within "
                       "them (higher is a cleaner grouping)" if ratio is not None else "")),
                "region_summary": summary_rows,
                "summary_csv": _asset(csv_rec),
                "map_layer": _categorical_layer(rec, _label_for(name, rec) or f"{meth} regions",
                                                "region", int(len(out)),
                                                [{"label": n} for n in region_names
                                                 if n in {str(v) for v in out["region"]}], key=layer_key),
                "notes": notes or None,
            })
        except ImportError as exc:
            return _fail(exc, "the package that the error names is not installed in this deployment; the "
                              "PySAL-backed tools (LISA, Gi*, regression) are unaffected")
        except Exception as exc:
            return _fail(exc, _SIB)

    # --- registration -----------------------------------------------------------------

    meta = {"category": "geo"}
    return [
        StructuredTool.from_function(func=accept_null_defaults(global_spatial_autocorrelation), name="global_spatial_autocorrelation",
            metadata=meta,
            description=(
                "Test whether a variable is spatially CLUSTERED — Moran's I, Geary's C and "
                "Getis-Ord G with permutation p-values. THE first question to ask about any "
                "choropleth or areal variable: 'is this pattern real or could it be random?', "
                "'is income spatially clustered?', 'is there spatial autocorrelation?'. Returns "
                "each statistic against its expected value under spatial randomness plus a "
                "plain-language verdict. Run before local_moran_lisa. `weights`: queen|rook|knn|"
                "distance_band|kernel. " + _SIB)),
        StructuredTool.from_function(func=accept_null_defaults(local_moran_lisa), name="local_moran_lisa", metadata=meta,
            description=(
                "LISA CLUSTER MAP (Local Moran's I) — puts the HOT SPOTS and COLD SPOTS on the "
                "user's interactive map. Answers 'which neighborhoods/counties/tracts are the "
                "hot spots', 'where are the clusters', 'show me a LISA map'. Every area is "
                "classified High-High (hot spot), Low-Low (cold spot), High-Low or Low-High "
                "(spatial outliers), or Not significant, and the layer is delivered as a "
                "CATEGORICAL map layer with a legend plus a CSV of per-area statistics and "
                "p-values. This is GeoDa's cluster map. " + _SIB)),
        StructuredTool.from_function(func=accept_null_defaults(local_getis_ord), name="local_getis_ord", metadata=meta,
            description=(
                "Getis-Ord Gi* HOT SPOT / COLD SPOT analysis — the ArcGIS-style hotspot map, "
                "banded by confidence (99%/95%). Use when the question is 'where are the "
                "clusters of HIGH values (or LOW values)' by intensity; use local_moran_lisa "
                "instead when spatial OUTLIERS matter too. `star=True` (default) includes each "
                "area in its own neighbourhood. `transform` defaults to \"B\" (binary weights, "
                "Getis and Ord's definition); pass \"R\" only when row-standardised Gi* is "
                "asked for. Result has `z_counts` (cells with z > 1.645/1.96/2.576 and below "
                "the negatives). Returns a categorical map layer with a legend "
                "plus a CSV of z-scores and p-values. " + _SIB)),
        StructuredTool.from_function(func=accept_null_defaults(moran_scatterplot), name="moran_scatterplot", metadata=meta,
            description=(
                "The MORAN SCATTERPLOT as a downloadable PNG: each area's value against its "
                "neighbours' average, coloured by LISA quadrant, with the regression line whose "
                "slope IS Moran's I. GeoDa's signature plot — use it to SHOW spatial "
                "autocorrelation and its outliers, alongside "
                "global_spatial_autocorrelation which states it numerically. " + _SIB)),
        StructuredTool.from_function(func=accept_null_defaults(spatial_regression), name="spatial_regression", metadata=meta,
            description=(
                "SPATIAL REGRESSION — 'does X explain Y?' done correctly for areal data, where "
                "plain OLS understates the standard errors because neighbours resemble each "
                "other. Fits OLS with Lagrange Multiplier spatial diagnostics and, by default "
                "(model='auto'), refits as a spatial LAG model (spillover between neighbours) or "
                "spatial ERROR model (shared unobserved factor) following the standard "
                "specification rule — it reports which it chose and why. model can also be "
                "ols|lag|error. `x_columns` is a LIST. Returns the coefficient table with "
                "p-values, fit statistics (R-squared/pseudo-R-squared, AIC, log-likelihood), the "
                "diagnostics, a coefficients CSV, and a residual map layer. " + _SIB)),
        StructuredTool.from_function(func=accept_null_defaults(regionalize), name="regionalize", metadata=meta,
            description=(
                "REGIONALIZATION — group areas into CONTIGUOUS regions similar on several "
                "variables, using GeoDa's own algorithms (SKATER, REDCAP, AZP, SCHC, max-p) or Ward's "
                "clustering for layers of any size (method='ward'). "
                "Answers 'group these tracts into 8 regions', 'build market areas / districts / "
                "sampling strata', 'cluster these counties but keep them connected'. Unlike "
                "k-means or cluster_points, every region is guaranteed to be a connected block "
                "on the map. `columns` is the LIST of variables to be similar on. method='maxp' "
                "maximises the region count subject to bound_column/min_bound (e.g. 50000 people "
                "each) and ignores n_regions. Returns a categorical region map with a legend and "
                "a per-region summary CSV. Needs polygons that form one connected block; a layer "
                "that falls into separate parts (islands, water, sliver gaps) is refused with the "
                "parts listed. " + _SIB)),
        StructuredTool.from_function(func=accept_null_defaults(spatial_weights), name="spatial_weights", metadata=meta,
            description=(
                "Build and INSPECT the spatial weights matrix ('who is next to whom') that every "
                "other spatial statistic depends on: neighbour counts, islands (areas with NO "
                "neighbours), sparsity, and a GeoDa-compatible .gal/.gwt download. Use it to "
                "DIAGNOSE a surprising LISA/Moran result — the weights are usually the reason — "
                "or when asked about contiguity/neighbours directly. `weights`: queen|rook|knn|"
                "distance_band|kernel; distance schemes are computed in a projected CRS so "
                "threshold_km is real kilometres. " + _SIB)),
    ]


__all__ = ["make_spatial_stats_tools"]
