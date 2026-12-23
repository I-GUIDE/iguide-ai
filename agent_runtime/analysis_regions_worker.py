"""One regionalisation, in a process of its own (stage 383).

    python -I analysis_regions_worker.py <folder>

GeoDa's algorithms hold a number for every pair of areas or search for minutes, and nothing can tell them to stop. On a
graph that they cannot divide they crash. The agent answers everybody from one process, so ``regionalize`` runs them
here, and ends this process when the user presses Stop or the time is over. It reads ``<folder>/job.json`` and writes
``<folder>/regions.json``: a number for each area, 1 for the largest region, and which part of the variance lies
between the regions. It imports nothing of ours.
"""

import json
import sys
from pathlib import Path


def ward(job):
    """Ward's clustering, which joins two groups only where they touch. GeoDa's schc makes the same regions with Ward's
    linkage, and holds every pair of areas for it."""
    import numpy as np
    from scipy import sparse
    from sklearn.cluster import AgglomerativeClustering

    near, x = job["neighbours"], np.column_stack(job["columns"])
    x = (x - x.mean(axis=0)) / np.where(x.std(axis=0) > 0, x.std(axis=0), 1.0)
    rows = np.repeat(np.arange(len(near)), [len(js) for js in near])
    touch = sparse.csr_matrix((np.ones(len(rows)), (rows, np.concatenate(near))), shape=(len(near), len(near)))
    found = AgglomerativeClustering(n_clusters=job["regions"], connectivity=touch, linkage="ward").fit_predict(x)
    sizes = np.bincount(found)
    within = sum(float(((x[found == g] - x[found == g].mean(axis=0)) ** 2).sum()) for g in range(len(sizes)))
    rank = np.argsort(np.argsort(-sizes, kind="stable"), kind="stable")
    return {"clusters": (rank[found] + 1).tolist(), "ratio": 1.0 - within / max(float((x ** 2).sum()), 1e-300)}


def geoda(job, folder):
    import pygeoda

    near, data, regions = job["neighbours"], job["columns"], job["regions"]
    listed = "".join(f"{i} {len(js)}\n{' '.join(map(str, js))}\n" for i, js in enumerate(near))
    (folder / "neighbours.gal").write_text(f"0 {len(near)} layer id\n{listed}", encoding="utf-8")
    w = pygeoda.read_gal(str(folder / "neighbours.gal"), [str(i) for i in range(len(near))])
    got = {
        "skater": lambda: pygeoda.skater(regions, w, data),
        # GeoDa's default linkage for REDCAP, and the one its docs recommend first.
        "redcap": lambda: pygeoda.redcap(regions, w, data, "fullorder-completelinkage"),
        "azp": lambda: pygeoda.azp_greedy(regions, w, data),
        "schc": lambda: pygeoda.schc(regions, w, data, "complete"),
        "maxp": lambda: pygeoda.maxp_greedy(w, data, job["bound"], job["min_bound"]),
    }[job["method"]]()
    ratio = next((value for key, value in got.items() if "ratio" in key.lower()), None)
    return {"clusters": [int(c) for c in got["Clusters"]], "ratio": ratio}


def main(folder):
    job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    try:
        result = ward(job) if job["method"] == "ward" else geoda(job, folder)
    except ImportError as exc:
        result = {"missing": str(exc)}
    (folder / "regions.json").write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
