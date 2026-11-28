"""Local mesh size from points on the input surface.

The user puts points with a target edge length on the surface that gets
meshed. They become a sizing field for fTetWild in three steps:

1. Background mesh: the embedding box and the object surface are
   tetrahedralized together by fTetWild (filtering off), so the tets fill the
   box and the object surface is embedded in them (tags tell the box and the
   object faces apart afterwards).
2. On the embedded object surface the size grows away from each point:
   h = h_i + (g - 1) * d along the surface edges (geodesic, not straight
   line), capped at the global edge length.
3. Into the volume by Laplace (harmonic in log h) with the object surface and
   the box boundary (global size) as Dirichlet data, then the growth limit
   h(p) <= h(q) + (g - 1) |p - q| over all edges so fTetWild gets a smooth,
   gradable field.

Pure Laplace with point constraints alone is not used for step 2: one point
would make the whole surface as fine as that point (a harmonic function with
one value is constant).
"""
from dataclasses import dataclass

import numpy as np

OBJECT_TAG, BOX_TAG = 1, 2      # fTetWild uses tag 0 for "no surface"
DEFAULT_GROWTH = 1.3
MIN_GROWTH = 1.05
# Background mesh edge length relative to the box diagonal: fine enough to
# carry the field, coarse enough to stay small (~1e5 tets)
BACKGROUND_EDGE_FRAC = 1 / 40


@dataclass
class SizingPoint:
    position: np.ndarray    # (3,) on the input surface, model units (mm)
    size: float             # target edge length there (mm)


@dataclass
class BackgroundMesh:
    vertices: np.ndarray        # (n, 3) float64, model units
    tetrahedra: np.ndarray      # (m, 4) int64, all inside the box
    object_faces: np.ndarray    # (k, 3) the embedded object surface
    box_faces: np.ndarray       # (b, 3) the box boundary


def background_edge_length(box_vertices) -> float:
    V = np.asarray(box_vertices, dtype=np.float64)
    return float(np.linalg.norm(V.max(axis=0) - V.min(axis=0))) * BACKGROUND_EDGE_FRAC


def build_background_mesh(mesher, surface_vertices, surface_triangles, box,
                          edge_length: float | None = None, progress=None) -> BackgroundMesh:
    """Tetrahedralize the box with the object surface embedded (one fTetWild
    run, filtering off) and keep the tets inside the box."""
    import igl

    SV = np.asarray(surface_vertices, dtype=np.float64)
    SF = np.asarray(surface_triangles, dtype=np.int64)
    BV = np.asarray(box.vertices, dtype=np.float64)
    BF = np.asarray(box.triangles, dtype=np.int64)
    V = np.vstack([SV, BV])
    F = np.vstack([SF, BF + len(SV)]).astype(np.int32)
    tags = np.r_[np.full(len(SF), OBJECT_TAG), np.full(len(BF), BOX_TAG)].astype(np.int32)
    if edge_length is None:
        edge_length = background_edge_length(BV)

    nodes, tets, faces = mesher.mesh_embedded(V, F, tags, edge_length, progress=progress)
    nodes = np.asarray(nodes, dtype=np.float64)
    tets = np.asarray(tets, dtype=np.int64)

    # fTetWild's own box is larger than ours: keep the tets inside our box
    centroids = nodes[tets].mean(axis=1)
    inside = np.abs(igl.winding_number(BV, BF, centroids)) > 0.5
    tets = tets[inside]
    used = np.zeros(len(nodes), dtype=bool)
    used[tets.ravel()] = True
    new_index = np.cumsum(used) - 1

    def remap(f):
        f = np.asarray(f, dtype=np.int64).reshape(-1, 3)
        f = f[used[f].all(axis=1)]
        return new_index[f]

    return BackgroundMesh(vertices=nodes[used], tetrahedra=new_index[tets],
                          object_faces=remap(faces.get(OBJECT_TAG, [])),
                          box_faces=remap(faces.get(BOX_TAG, [])))


def _edges(elements) -> np.ndarray:
    E = np.asarray(elements, dtype=np.int64)
    k = E.shape[1]
    pairs = np.vstack([E[:, [a, b]] for a in range(k) for b in range(a + 1, k)])
    pairs.sort(axis=1)
    return np.unique(pairs, axis=0)


def _grow(vertices, edges, n_nodes, seeds, seed_values, h_max, growth) -> np.ndarray:
    """h(v) = min(h_max, min over seeds s of value_s + (g - 1) * d(s, v)),
    d = shortest path along the edges. One Dijkstra from a virtual source
    joined to every seed with weight value_s / (g - 1)."""
    import scipy.sparse as sp      # scipy/igl on use: keeps app startup fast
    from scipy.sparse.csgraph import dijkstra

    rate = growth - 1.0
    L = np.linalg.norm(vertices[edges[:, 0]] - vertices[edges[:, 1]], axis=1)
    src = n_nodes
    seeds = np.asarray(seeds, dtype=np.int64)
    w_seed = np.asarray(seed_values, dtype=np.float64) / rate
    rows = np.r_[edges[:, 0], edges[:, 1], np.full(len(seeds), src)]
    cols = np.r_[edges[:, 1], edges[:, 0], seeds]
    # csgraph treats explicit zeros as missing edges
    w = np.maximum(np.r_[L, L, w_seed], 1e-300)
    G = sp.coo_matrix((w, (rows, cols)), shape=(n_nodes + 1, n_nodes + 1)).tocsr()
    d = dijkstra(G, directed=True, indices=src, min_only=False)[:n_nodes]
    return np.minimum(h_max, rate * d)


def surface_sizes(vertices, faces, points: list[SizingPoint], h_global: float,
                  growth: float = DEFAULT_GROWTH) -> np.ndarray:
    """Target size per vertex on the surface (vertices not on it: h_global).
    Each point seeds the corners of its closest face with its size plus the
    growth over the distance to that corner."""
    import igl

    V = np.asarray(vertices, dtype=np.float64)
    F = np.asarray(faces, dtype=np.int64)
    h = np.full(len(V), float(h_global))
    if not points or len(F) == 0:
        return h
    growth = max(float(growth), MIN_GROWTH)
    P = np.array([p.position for p in points], dtype=np.float64).reshape(-1, 3)
    sizes = np.array([p.size for p in points], dtype=np.float64)
    _, face, _ = igl.point_mesh_squared_distance(P, V, F)
    corners = F[np.asarray(face, dtype=np.int64)]                       # (k, 3)
    dist = np.linalg.norm(V[corners] - P[:, None, :], axis=2)           # (k, 3)
    seed_values = sizes[:, None] + (growth - 1.0) * dist
    return _grow(V, _edges(F), len(V), corners.ravel(), seed_values.ravel(),
                 h_global, growth)


def harmonic_extension(vertices, tetrahedra, fixed, fixed_values) -> np.ndarray:
    """Solve Laplace (cotangent weights) for the free vertices with the given
    Dirichlet values, clamped to the range of the boundary data (cotangent
    weights can be negative on poor tets)."""
    import igl
    import scipy.sparse as sp
    from scipy.sparse.linalg import spsolve

    V = np.asarray(vertices, dtype=np.float64)
    T = np.asarray(tetrahedra, dtype=np.int64)
    n = len(V)
    u = np.zeros(n)
    fixed = np.asarray(fixed, dtype=np.int64)
    u[fixed] = fixed_values
    is_fixed = np.zeros(n, dtype=bool)
    is_fixed[fixed] = True
    free = np.flatnonzero(~is_fixed)
    if len(free) == 0:
        return u
    L = igl.cotmatrix(V, T).tocsr()
    # Vertices in no tet have empty rows: keep them at the mean
    L_ff = L[free][:, free]
    rhs = -L[free][:, fixed] @ u[fixed]
    empty = np.asarray(np.abs(L_ff).sum(axis=1)).ravel() == 0
    if empty.any():
        L_ff = L_ff + sp.diags(empty.astype(float))
        rhs[empty] = np.mean(fixed_values) if len(fixed_values) else 0.0
    u[free] = spsolve(L_ff.tocsc(), rhs)
    lo, hi = (np.min(fixed_values), np.max(fixed_values)) if len(fixed_values) else (0, 0)
    return np.clip(u, lo, hi)


def limit_growth(vertices, elements, h, growth: float = DEFAULT_GROWTH) -> np.ndarray:
    """Smallest field <= h with h(p) <= h(q) + (g - 1) |p - q| on all edges."""
    V = np.asarray(vertices, dtype=np.float64)
    h = np.asarray(h, dtype=np.float64)
    growth = max(float(growth), MIN_GROWTH)
    return _grow(V, _edges(elements), len(V), np.arange(len(V)), h, float(h.max()), growth)


def sizing_field(background: BackgroundMesh, points: list[SizingPoint], h_global: float,
                 growth: float = DEFAULT_GROWTH) -> np.ndarray:
    """Target edge length per background mesh vertex."""
    V, T = background.vertices, background.tetrahedra
    h_s = surface_sizes(V, background.object_faces, points, h_global, growth)
    on_object = np.unique(background.object_faces)
    on_box = np.setdiff1d(np.unique(background.box_faces), on_object)
    fixed = np.r_[on_object, on_box]
    values = np.log(np.r_[h_s[on_object], np.full(len(on_box), float(h_global))])
    h = np.exp(harmonic_extension(V, T, fixed, values))
    return np.minimum(limit_growth(V, T, h, growth), float(h_global))
