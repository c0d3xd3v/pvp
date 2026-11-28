import importlib.util

import numpy as np
import pytest

from pvp.services import sizing
from pvp.services.sizing import SizingPoint


def _grid_tets(n=8, size=1.0):
    """[0, size]^3 as a structured tet mesh (6 tets per cube) and its
    boundary faces."""
    import igl
    x = np.linspace(0, size, n + 1)
    V = np.array(np.meshgrid(x, x, x, indexing="ij")).reshape(3, -1).T
    idx = np.arange(len(V)).reshape(n + 1, n + 1, n + 1)
    c = np.stack([idx[:-1, :-1, :-1], idx[1:, :-1, :-1], idx[1:, 1:, :-1], idx[:-1, 1:, :-1],
                  idx[:-1, :-1, 1:], idx[1:, :-1, 1:], idx[1:, 1:, 1:], idx[:-1, 1:, 1:]],
                 axis=-1).reshape(-1, 8)
    split = [(0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6)]
    T = np.vstack([c[:, list(s)] for s in split])
    F = igl.boundary_facets(T)
    F = F[0] if isinstance(F, tuple) else F
    return V, T, np.asarray(F, dtype=np.int64)


def _edge_ok(V, E, h, growth):
    L = np.linalg.norm(V[E[:, 0]] - V[E[:, 1]], axis=1)
    return np.all(np.abs(h[E[:, 0]] - h[E[:, 1]]) <= (growth - 1) * L + 1e-9)


def test_surface_sizes_grow_from_the_point_along_the_surface():
    V, T, F = _grid_tets(10)
    p = SizingPoint(np.array([0.0, 0.0, 0.0]), 0.01)
    h = sizing.surface_sizes(V, F, [p], h_global=0.2, growth=1.3)
    on_surface = np.unique(F)
    assert h[0] == pytest.approx(0.01)
    assert h.max() == pytest.approx(0.2)
    # Interior vertices are not on the surface: global size
    interior = np.setdiff1d(np.arange(len(V)), on_surface)
    assert np.all(h[interior] == 0.2)
    # Growth limit along the surface edges, and monotone away from the point
    assert _edge_ok(V, sizing._edges(F), h, 1.3)
    d = np.linalg.norm(V[on_surface], axis=1)
    near, far = on_surface[d < 0.15], on_surface[d > 0.5]
    assert h[near].max() < h[far].min()


def test_surface_sizes_without_points_is_global():
    V, T, F = _grid_tets(3)
    assert np.all(sizing.surface_sizes(V, F, [], 0.5) == 0.5)


def test_harmonic_extension_reproduces_linear_fields():
    V, T, F = _grid_tets(6)
    fixed = np.unique(F)
    f = lambda P: 1.0 + 2.0 * P[:, 0] - 0.5 * P[:, 2]
    u = sizing.harmonic_extension(V, T, fixed, f(V[fixed]))
    assert u == pytest.approx(f(V), abs=1e-8)


def test_limit_growth():
    V, T, F = _grid_tets(6)
    h = np.full(len(V), 1.0)
    h[0] = 0.01
    limited = sizing.limit_growth(V, T, h, growth=1.2)
    assert limited[0] == pytest.approx(0.01)
    assert np.all(limited <= h + 1e-12)
    assert _edge_ok(V, sizing._edges(T), limited, 1.2)


def test_sizing_field_on_a_synthetic_background():
    """Object = inner cube [0.25, 0.75]^3 of the box grid [0, 1]^3."""
    V, T, F = _grid_tets(8)
    idx = np.arange(len(V))
    inner = np.all((V >= 0.25 - 1e-9) & (V <= 0.75 + 1e-9), axis=1)
    # inner cube boundary faces: faces whose vertices lie in the inner cube and
    # on one of its planes
    on_plane = np.any(np.isclose(V, 0.25) | np.isclose(V, 0.75), axis=1) & inner
    E = sizing._edges(T)
    tris = np.vstack([T[:, [0, 1, 2]], T[:, [0, 1, 3]], T[:, [0, 2, 3]], T[:, [1, 2, 3]]])
    tris = np.unique(np.sort(tris, axis=1), axis=0)
    P = V[tris]
    same_plane = np.zeros(len(tris), dtype=bool)
    for ax in range(3):
        for c in (0.25, 0.75):
            same_plane |= np.all(np.isclose(P[:, :, ax], c), axis=1)
    obj = tris[same_plane & on_plane[tris].all(axis=1)]
    bg = sizing.BackgroundMesh(V, T, obj, F)
    corner = np.array([0.25, 0.25, 0.25])
    h = sizing.sizing_field(bg, [SizingPoint(corner, 0.02)], h_global=0.3, growth=1.3)
    k = idx[np.all(np.isclose(V, corner), axis=1)][0]
    assert h[k] == pytest.approx(0.02)
    assert np.all(h[np.unique(F)] <= 0.3 + 1e-12)
    assert np.all(h <= 0.3 + 1e-12) and h.min() > 0
    assert _edge_ok(V, E, h, 1.3)
    # Far corner of the box keeps the global size
    assert h[-1] == pytest.approx(0.3)


@pytest.mark.skipif(importlib.util.find_spec("pyFloatTetwildWrapper") is None,
                    reason="needs pyFloatTetwildWrapper")
def test_local_size_refines_the_mesh_at_the_point():
    from pvp.geometry.bounding_box import bounding_box_mesh
    from pvp.meshing.FTetWildMesher import FTetWildMesher
    cube = bounding_box_mesh(np.array([[0, 0, 0], [100, 100, 100.0]]), scale=1.0)
    box = bounding_box_mesh(cube.vertices, scale=1.5)
    m = FTetWildMesher()
    bg = sizing.build_background_mesh(m, cube.vertices, cube.triangles, box)
    assert len(bg.object_faces) and len(bg.box_faces)
    # Embedded object faces lie on the cube surface
    P = bg.vertices[bg.object_faces].reshape(-1, 3)
    assert np.all(np.min(np.minimum(np.abs(P), np.abs(P - 100)), axis=1) < 1.0)
    h = sizing.sizing_field(bg, [SizingPoint(np.zeros(3), 1.0)], 20.0)
    params = {"ideal_edge_length": 20.0, "eps": 0.5}
    r = m.mesh(cube.vertices, cube.triangles, params,
               sizing=(bg.vertices, bg.tetrahedra, h))
    N, T = r.vertices, r.tetrahedra
    E = sizing._edges(T)
    L = np.linalg.norm(N[E[:, 0]] - N[E[:, 1]], axis=1)
    mid = np.linalg.norm((N[E[:, 0]] + N[E[:, 1]]) / 2, axis=1)
    assert L[mid < 5].mean() < 5.0
    assert L[mid > 80].mean() > 12.0
