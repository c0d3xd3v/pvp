"""Element quality of tet meshes (NumPy only, vectorized over all tets).

Measures (one value per tet):
  min_dihedral     smallest dihedral angle in degrees (regular tet: 70.53)
  max_dihedral     largest dihedral angle in degrees (regular tet: 70.53)
  scaled_jacobian  signed volume over the largest product of the three edge
                   lengths at a corner, scaled so a regular tet gives 1;
                   <= 0 means degenerate / inverted
  radius_ratio     3 * inradius / circumradius, 1 = regular, 0 = degenerate

The sign of the scaled Jacobian is taken relative to the mesh's dominant
orientation, so it does not depend on whether the mesher writes positive or
negative tets; a tet that points the other way than most is inverted.
"""

import numpy as np

# Order of tets per measure from worst to best: "asc" = small values are bad.
MEASURES = {
    "min_dihedral":    {"label": "Min. dihedral angle (°)", "worst": "asc",  "range": (0.0, 90.0)},
    "max_dihedral":    {"label": "Max. dihedral angle (°)", "worst": "desc", "range": (60.0, 180.0)},
    "scaled_jacobian": {"label": "Scaled Jacobian",         "worst": "asc",  "range": (-1.0, 1.0)},
    "radius_ratio":    {"label": "Radius ratio",            "worst": "asc",  "range": (0.0, 1.0)},
}

# Rule-of-thumb limits for structural FEM with linear/quadratic tets; tets
# beyond them are counted as "poor" in summary().
POOR = {
    "min_dihedral":    ("<", 5.0),
    "max_dihedral":    (">", 175.0),
    "scaled_jacobian": ("<", 0.1),
    "radius_ratio":    ("<", 0.1),
}

# Local vertex pairs of the six edges, and per edge the two faces (by the
# vertex opposite to them) that meet there.
_EDGES = np.array([[0, 1], [0, 2], [0, 3], [1, 2], [1, 3], [2, 3]])
_EDGE_FACES = np.array([[2, 3], [1, 3], [1, 2], [0, 3], [0, 2], [0, 1]])
# Face opposite vertex i
_FACES = np.array([[1, 2, 3], [0, 3, 2], [0, 1, 3], [0, 2, 1]])


def tet_metrics(vertices, tetrahedra) -> dict[str, np.ndarray]:
    V = np.asarray(vertices, dtype=np.float64)
    T = np.asarray(tetrahedra, dtype=np.int64)
    if len(T) == 0:
        empty = np.zeros(0)
        return {k: empty for k in (*MEASURES, "volume")}
    P = V[T]                                     # (n, 4, 3)
    a = P[:, 1] - P[:, 0]
    b = P[:, 2] - P[:, 0]
    c = P[:, 3] - P[:, 0]
    bxc = np.cross(b, c)
    det = np.einsum("ij,ij->i", a, bxc)          # 6 * signed volume
    orientation = 1.0 if np.median(det) >= 0 else -1.0
    det_o = det * orientation
    tiny = np.finfo(np.float64).tiny

    # Face normals, scaled by twice the face area. With the orientation
    # fixed up they point outwards for every non-inverted tet.
    F = P[:, _FACES]                             # (n, 4, 3, 3)
    N = np.cross(F[:, :, 1] - F[:, :, 0], F[:, :, 2] - F[:, :, 0]) * orientation
    area2 = np.linalg.norm(N, axis=2)            # (n, 4)
    Nu = N / np.maximum(area2, tiny)[:, :, None]
    n1 = Nu[:, _EDGE_FACES[:, 0]]
    n2 = Nu[:, _EDGE_FACES[:, 1]]
    cos = np.clip(np.einsum("ijk,ijk->ij", n1, n2), -1.0, 1.0)
    # Angles don't change under mirroring, so an inverted tet keeps its
    # angles here; it shows up through the scaled Jacobian / radius ratio.
    dihedral = 180.0 - np.degrees(np.arccos(cos))  # (n, 6)

    L = np.linalg.norm(P[:, _EDGES[:, 1]] - P[:, _EDGES[:, 0]], axis=2)  # (n, 6)
    # edges per corner: 0: 01 02 03, 1: 01 12 13, 2: 02 12 23, 3: 03 13 23
    corner = np.stack([L[:, 0] * L[:, 1] * L[:, 2],
                       L[:, 0] * L[:, 3] * L[:, 4],
                       L[:, 1] * L[:, 3] * L[:, 5],
                       L[:, 2] * L[:, 4] * L[:, 5]], axis=1)
    sj = np.sqrt(2.0) * det_o / np.maximum(corner.max(axis=1), tiny)

    # Radius ratio
    vol = np.abs(det) / 6.0
    r_in = 3.0 * vol / np.maximum(area2.sum(axis=1) / 2.0, tiny)
    num = (np.einsum("ij,ij->i", a, a)[:, None] * bxc
           + np.einsum("ij,ij->i", b, b)[:, None] * np.cross(c, a)
           + np.einsum("ij,ij->i", c, c)[:, None] * np.cross(a, b))
    with np.errstate(divide="ignore", invalid="ignore"):
        R = np.linalg.norm(num, axis=1) / np.abs(2.0 * det)
        rr = np.where(np.isfinite(R) & (R > 0), 3.0 * r_in / R, 0.0)
    rr = np.where(det_o > 0, np.clip(rr, 0.0, 1.0), 0.0)

    return {
        "min_dihedral": dihedral.min(axis=1),
        "max_dihedral": dihedral.max(axis=1),
        "scaled_jacobian": np.clip(sj, -1.0, 1.0),
        "radius_ratio": rr,
        "volume": det_o / 6.0,
    }


def poor_mask(name: str, values) -> np.ndarray:
    op, limit = POOR[name]
    values = np.asarray(values)
    return values < limit if op == "<" else values > limit


def worst_order(name: str, values) -> np.ndarray:
    """Tet indices from worst to best for this measure."""
    values = np.asarray(values)
    order = np.argsort(values, kind="stable")
    return order[::-1] if MEASURES[name]["worst"] == "desc" else order


def summary(metrics: dict[str, np.ndarray]) -> dict:
    """Per measure: min, max, mean, 1 % / 50 % percentiles, poor count, the
    worst value; plus the number of tets and of inverted tets."""
    n = len(metrics["volume"])
    out = {"tets": n, "inverted": int(np.sum(metrics["volume"] <= 0)) if n else 0}
    for name in MEASURES:
        v = metrics[name]
        if n == 0:
            out[name] = None
            continue
        worst = v[worst_order(name, v)[0]]
        out[name] = {
            "min": float(v.min()), "max": float(v.max()), "mean": float(v.mean()),
            "p01": float(np.percentile(v, 1 if MEASURES[name]["worst"] == "asc" else 99)),
            "median": float(np.median(v)),
            "worst": float(worst),
            "poor": int(np.sum(poor_mask(name, v))),
        }
    return out


def histogram(name: str, values, bins: int = 20) -> tuple[np.ndarray, np.ndarray]:
    """(counts, edges) over the measure's fixed range, so histograms of
    different meshes are comparable. Values outside are put in the end bins."""
    lo, hi = MEASURES[name]["range"]
    v = np.clip(np.asarray(values, dtype=np.float64), lo, hi)
    return np.histogram(v, bins=bins, range=(lo, hi))


def bin_index(name: str, values, bins: int = 20) -> np.ndarray:
    """Per value the histogram() bin it is counted in."""
    lo, hi = MEASURES[name]["range"]
    v = np.clip(np.asarray(values, dtype=np.float64), lo, hi)
    edges = np.histogram_bin_edges(v, bins=bins, range=(lo, hi))
    # numpy bins are half-open [a, b) except the last one, which is closed
    return np.minimum(np.searchsorted(edges, v, side="right") - 1, bins - 1)
