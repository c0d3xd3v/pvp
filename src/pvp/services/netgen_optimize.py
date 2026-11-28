"""Improve a finished tet mesh with Netgen's volume optimizer.

Netgen ships with pvp anyway (export, tests). Its optimizer only moves
interior nodes and swaps faces with strategy "mstm" (move, swap, ...): the
boundary triangles, every node number and the element count/size stay as they
are, so the boundary triangles, face map and partitions of the mesher's
result stay valid; only the tets and interior node positions change. Combine
("c") and divide ("d") would also coarsen/refine and renumber nodes, so they
are not used.

Several regions (bodies) are kept apart: faces between two regions go in as
interface surface elements, which Netgen keeps fixed like the boundary.
"""
import numpy as np

STRATEGY = "mstm"

# Local faces of a tet, opposite vertex j
_FACES = np.array([[1, 2, 3], [0, 2, 3], [0, 1, 3], [0, 1, 2]])


def _signed6(P, T):
    a, b, c = (P[T[:, k]] - P[T[:, 0]] for k in (1, 2, 3))
    return np.einsum("ij,ij->i", np.cross(a, b), c)


def _orient_negative(P, T):
    """Netgen's own tets have det(p1-p0, p2-p0, p3-p0) < 0."""
    T = T.copy()
    flip = _signed6(P, T) > 0
    T[flip, 2], T[flip, 3] = T[flip, 3], T[flip, 2].copy()
    return T


def _tet_faces(T):
    """All 4n faces: (sorted vertex triples, tet index, opposite vertex)."""
    n = len(T)
    faces = T[:, _FACES].reshape(-1, 3)
    tet = np.repeat(np.arange(n), 4)
    opp = T.reshape(-1)          # vertex j is opposite face j
    return np.sort(faces, axis=1), tet, opp


def _find(sorted_keys, query):
    """Index of each query row in the lexicographically sorted keys (-1 if missing)."""
    kv = np.ascontiguousarray(sorted_keys).view([("", sorted_keys.dtype)] * 3).ravel()
    qv = np.ascontiguousarray(query).view([("", query.dtype)] * 3).ravel()
    i = np.searchsorted(kv, qv)
    i = np.minimum(i, len(kv) - 1)
    return np.where(kv[i] == qv, i, -1)


def _outward(P, tris, opposite):
    """Flip triangles whose normal points towards the opposite tet vertex."""
    tris = tris.copy()
    n = np.cross(P[tris[:, 1]] - P[tris[:, 0]], P[tris[:, 2]] - P[tris[:, 0]])
    inward = np.einsum("ij,ij->i", n, P[opposite] - P[tris[:, 0]]) > 0
    tris[inward, 1], tris[inward, 2] = tris[inward, 2], tris[inward, 1].copy()
    return tris


def optimize(vertices, tetrahedra, triangles, regions=None, steps: int = 3):
    """Returns (vertices, tetrahedra, regions) with the same node numbering;
    `triangles` (the boundary) stays valid as it is. regions: body per tet or
    None. Raises ValueError if Netgen changed the boundary or the node count
    (it shouldn't with this strategy)."""
    import netgen.meshing as nm      # ~0.15 s, only needed here

    P = np.ascontiguousarray(vertices, dtype=np.float64)
    T = _orient_negative(P, np.asarray(tetrahedra, dtype=np.int64))
    F = np.asarray(triangles, dtype=np.int64)
    R = (np.zeros(len(T), dtype=np.int64) if regions is None
         else np.asarray(regions, dtype=np.int64))
    if len(T) == 0:
        return P.copy(), T, (None if regions is None else R.copy())

    keys, tet, opp = _tet_faces(T)
    order = np.lexsort(keys.T[::-1])
    keys, tet, opp = keys[order], tet[order], opp[order]

    # Boundary triangles: domain of their tet inside, outward normal
    hit = _find(keys, np.sort(F, axis=1))
    if np.any(hit < 0):
        raise ValueError(f"{int(np.sum(hit < 0))} boundary triangles are no tet face")
    F_out = _outward(P, F, opp[hit])
    F_region = R[tet[hit]]

    # Interfaces: faces shared by two tets of different regions
    same = np.all(keys[1:] == keys[:-1], axis=1)
    pair = np.flatnonzero(same)                      # rows i, i+1 are one face
    pair = pair[R[tet[pair]] != R[tet[pair + 1]]]

    m = nm.Mesh(dim=3)
    m.AddPoints(P)
    labels = np.unique(R)
    domain = {int(r): d + 1 for d, r in enumerate(labels)}
    surfnr = 0
    for r in labels:
        sel = F_region == r
        if not np.any(sel):
            continue
        surfnr += 1
        fd = m.Add(nm.FaceDescriptor(bc=surfnr, domin=domain[int(r)], domout=0, surfnr=surfnr))
        m.AddElements(dim=2, index=fd, data=np.ascontiguousarray(F_out[sel], dtype=np.int32))
    if len(pair):
        ra, rb = R[tet[pair]], R[tet[pair + 1]]
        # normal out of the first tet: its region is domin (normal points
        # from domin to domout, as for the boundary)
        tris = _outward(P, keys[pair], opp[pair])
        for a, b in sorted(set(zip(ra.tolist(), rb.tolist()))):
            sel = (ra == a) & (rb == b)
            surfnr += 1
            fd = m.Add(nm.FaceDescriptor(bc=surfnr, domin=domain[a], domout=domain[b],
                                         surfnr=surfnr))
            m.AddElements(dim=2, index=fd, data=np.ascontiguousarray(tris[sel], dtype=np.int32))
    for r in labels:
        sel = R == r
        m.AddElements(dim=3, index=domain[int(r)], data=np.ascontiguousarray(T[sel], dtype=np.int32))

    n_surface = len(m.Elements2D().NumPy())
    m.OptimizeVolumeMesh(nm.MeshingParameters(optimize3d=STRATEGY, optsteps3d=int(steps)))

    P2 = np.array(m.Coordinates(), dtype=np.float64)
    els = m.Elements3D().NumPy()
    T2 = els["nodes"][:, :4].astype(np.int64) - 1
    R2 = np.asarray(labels)[els["index"].astype(np.int64) - 1]
    if len(P2) != len(P) or len(m.Elements2D().NumPy()) != n_surface:
        raise ValueError("Netgen changed the node or boundary count")
    boundary_nodes = np.unique(F)
    if not np.array_equal(P2[boundary_nodes], P[boundary_nodes]):
        raise ValueError("Netgen moved boundary nodes")
    # Unused nodes (shouldn't happen without combine) would break exports
    if len(np.setdiff1d(np.arange(len(P2)), np.unique(T2))):
        raise ValueError("Netgen left unused nodes")
    return P2, T2, (None if regions is None else R2)
