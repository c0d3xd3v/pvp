import numpy as np
import pytest

from pvp.services import netgen_optimize, quality


def jitter_interior(P, F, amount, seed=0):
    """Move interior nodes randomly to make the mesh worse (not inverted)."""
    rng = np.random.default_rng(seed)
    P = P.copy()
    inner = np.setdiff1d(np.arange(len(P)), np.unique(F))
    P[inner] += rng.uniform(-amount, amount, (len(inner), 3))
    return P


def surface_set(P, F):
    return {tuple(sorted(map(tuple, np.round(P[f], 12)))) for f in F}


@pytest.fixture(scope="module")
def bad_cube(unit_cube):
    P, T, F = unit_cube
    Pj = jitter_interior(P, F, 0.06)
    assert np.all(quality.tet_metrics(Pj, T)["scaled_jacobian"] > 0)
    return Pj, T, F


def test_improves_and_keeps_the_boundary(bad_cube):
    P, T, F = bad_cube
    before = quality.summary(quality.tet_metrics(P, T))
    P2, T2, R2 = netgen_optimize.optimize(P, T, F)
    after = quality.summary(quality.tet_metrics(P2, T2))
    assert R2 is None
    assert len(P2) == len(P)
    assert np.array_equal(P2[np.unique(F)], P[np.unique(F)])
    assert after["inverted"] == 0
    assert quality.tet_metrics(P2, T2)["volume"].sum() == pytest.approx(1.0)
    assert after["scaled_jacobian"]["min"] > before["scaled_jacobian"]["min"]
    # the boundary triangles are still faces of the new tets
    faces = {tuple(sorted(t[list(f)])) for t in T2 for f in ((1, 2, 3), (0, 2, 3), (0, 1, 3), (0, 1, 2))}
    assert all(tuple(sorted(f)) in faces for f in F)


def test_regions_stay_apart(two_cubes):
    P, T, F, R = two_cubes
    Pj = jitter_interior(P, F, 0.05, seed=1)
    P2, T2, R2 = netgen_optimize.optimize(Pj, T, F, regions=R)
    m = quality.tet_metrics(P2, T2)
    assert np.all(m["volume"] > 0)
    for r in (0, 1):
        sel = R2 == r
        assert m["volume"][sel].sum() == pytest.approx(1.0)
        z = P2[T2[sel]].mean(axis=1)[:, 2]
        assert np.all((z > r) & (z < r + 1))     # body r is the cube z in [r, r+1]


def test_conforming_interface_is_kept(unit_cube):
    """One mesh, two regions split at x = 0.5 by tet centroid: the faces
    between them must survive as they are."""
    P, T, F = unit_cube
    R = (P[T].mean(axis=1)[:, 0] > 0.5).astype(np.int64)
    Pj = jitter_interior(P, F, 0.04, seed=2)
    keys = np.sort(T[:, netgen_optimize._FACES].reshape(-1, 3), axis=1)
    rt = np.repeat(R, 4)
    u, inv = np.unique(keys, axis=0, return_inverse=True)
    inv = inv.ravel()
    interface = [tuple(u[k]) for k in range(len(u))
                 if np.sum(inv == k) == 2 and len(set(rt[inv == k])) == 2]
    assert interface
    nodes = np.unique(np.array(interface))
    P2, T2, R2 = netgen_optimize.optimize(Pj, T, F, regions=R)
    assert np.array_equal(P2[nodes], Pj[nodes])        # interface nodes fixed
    assert np.sum(R2 == 0) > 0 and np.sum(R2 == 1) > 0
    m = quality.tet_metrics(P2, T2)
    assert m["volume"].sum() == pytest.approx(1.0) and np.all(m["volume"] > 0)
    # each region's volume is unchanged: the interface didn't move
    v0 = quality.tet_metrics(Pj, T)["volume"]
    for r in (0, 1):
        assert m["volume"][R2 == r].sum() == pytest.approx(v0[R == r].sum())


def test_rejects_a_boundary_that_is_not_on_the_tets(unit_cube):
    P, T, F = unit_cube
    with pytest.raises(ValueError):
        netgen_optimize.optimize(P, T, np.array([[0, 1, len(P) - 1]]))
