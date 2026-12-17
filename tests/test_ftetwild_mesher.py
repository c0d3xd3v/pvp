"""Needs the compiled pyFloatTetwildWrapper module (pip install -e .)."""
import numpy as np
import pytest

pytest.importorskip("pyFloatTetwildWrapper")
from pvp.meshing.FTetWildMesher import FTetWildMesher   # noqa: E402


def test_parameters_reach_ftetwild(unit_cube):
    P, T, F = unit_cube
    # Unit cube: bbox diagonal = sqrt(3). Edge lengths picked so fine << coarse
    # relative to that diagonal (the two values below match the former
    # 0.3 / 0.05 relative-to-bbox-diagonal defaults).
    import numpy as np
    bbox_diag = float(np.linalg.norm(P.max(axis=0) - P.min(axis=0)))
    coarse = FTetWildMesher().mesh(P, F, {"ideal_edge_length": 0.3 * bbox_diag})
    fine   = FTetWildMesher().mesh(P, F, {"ideal_edge_length": 0.05 * bbox_diag})
    assert len(fine.tetrahedra) > 2 * len(coarse.tetrahedra)


def test_result_is_in_input_coordinates(unit_cube):
    P, T, F = unit_cube
    r = FTetWildMesher().mesh(P, F, {})
    assert r.vertices.min(axis=0) == pytest.approx([0, 0, 0], abs=1e-3)
    assert r.vertices.max(axis=0) == pytest.approx([1, 1, 1], abs=1e-3)
    assert r.triangles.shape[1] == 3 and r.tetrahedra.shape[1] == 4


@pytest.fixture(scope="module")
def two_cube_surface(unit_cube):
    """Input surface of two unit cubes touching on z=1, one solid each."""
    P, T, F = unit_cube
    V = np.vstack([P, P + [0, 0, 1]])
    S = np.vstack([F, F + len(P)])
    return V, S, [(0, np.arange(len(F))), (1, np.arange(len(F), len(S)))]


def _volume(V, T):
    a, b, c, d = (V[T[:, i]] for i in range(4))
    return np.abs(np.einsum("ij,ij->i", np.cross(b - a, c - a), d - a)).sum() / 6


@pytest.mark.parametrize("mode", ["conforming", "per_body"])
def test_touching_bodies_stay_apart(two_cube_surface, mode):
    from pvp.services import multibody
    V, S, bodies = two_cube_surface
    r, face_map, regions = multibody.mesh_bodies(
        FTetWildMesher(), V, S, bodies, {"ideal_edge_length": 0.3}, mode)
    X, T = r.vertices, r.tetrahedra
    for label in (0, 1):
        tets = T[regions == label]
        assert _volume(X, tets) == pytest.approx(1.0, rel=1e-3)
        nodes = np.unique(tets)
        wrong = nodes[(X[nodes, 2] > 1 + 1e-6) if label == 0 else (X[nodes, 2] < 1 - 1e-6)]
        assert len(wrong) == 0, (
            f"body {label}: {len(wrong)} nodes on the wrong side of z=1, "
            f"worst by {np.abs(X[wrong, 2] - 1).max():.3g}, at {X[wrong][:3].round(4).tolist()}")

    on_contact = np.abs(X[:, 2] - 1) < 1e-6
    used_by = [np.zeros(len(X), bool) for _ in (0, 1)]
    for label in (0, 1):
        used_by[label][T[regions == label].ravel()] = True
    shared = on_contact & used_by[0] & used_by[1]
    contact_tris = np.all(on_contact[r.triangles], axis=1)
    if mode == "conforming":
        assert shared.sum() > 4 and not contact_tris.any()   # interface is interior
    else:
        assert not shared.any() and contact_tris.any()       # duplicated, on the boundary
        # each contact face maps to the input triangles of its own body
        tri_label = multibody.boundary_regions(T, regions, r.triangles)
        assert np.array_equal(face_map >= len(bodies[0][1]), tri_label == 1)


def test_run_stats_say_why_the_optimization_stopped(unit_cube):
    P, T, F = unit_cube
    m = FTetWildMesher()
    if not hasattr(m._wrapper(10.0, 0.05, 1e-3, None), "getRunStats"):
        pytest.skip("wrapper built without getRunStats")
    coarse = {"ideal_edge_length": 0.5, "eps": 0.005}
    (s,) = m.mesh(P, F, dict(coarse, stop_energy=100.0)).runs
    assert s["stop_reason"] == "stop_energy" and s["max_energy"] <= 100.0
    # an unreachable target: fTetWild refines a lot, so only two iterations
    (s,) = m.mesh(P, F, dict(coarse, stop_energy=4.0, max_its=2)).runs
    assert s["stop_reason"] == "max_its" and s["iterations"] == 2
    assert s["max_iterations"] == 2 and s["stop_energy"] == 4.0
    assert 0 < s["kept_max_energy"] <= s["max_energy"] + 1e-9


def test_run_summary_texts():
    base = {"iterations": 23, "max_iterations": 80, "stop_energy": 7.0,
            "max_energy": 12.4, "kept_max_energy": 6.1}
    summary = FTetWildMesher.run_summary
    assert summary([]) == "" and summary([{}]) == ""
    assert "target 7 reached after 23" in summary([dict(base, stop_reason="stop_energy")])
    stalled = summary([dict(base, stop_reason="stalled")])
    assert "no further improvement" in stalled and "12.4" in stalled and "6.1" in stalled
    assert "iteration limit 80" in summary([dict(base, stop_reason="max_its")])
    two = summary([dict(base, stop_reason="stalled"), dict(base, stop_reason="stop_energy")])
    assert two.splitlines()[0].startswith("Part 1: ") and two.splitlines()[1].startswith("Part 2: ")


def test_cancel_before_the_run_is_not_lost(unit_cube):
    # A cancel that comes while no fTetWild run is registered (between runs,
    # during setup) aborts the next run of the job instead of vanishing.
    from pvp.meshing.FTetWildMesher import MeshingCancelled
    P, T, F = unit_cube
    m = FTetWildMesher()
    m.request_cancel()
    with pytest.raises(MeshingCancelled):
        m.mesh(P, F, {})
    m.reset_cancel()      # next job
    assert len(m.mesh(P, F, {}).tetrahedra) > 0


def test_cancel_stops_within_a_stage():
    # Fine sphere: fTetWild spends seconds in single stages (triangle
    # insertion, the collapse pass before the first optimizer iteration)
    # that used to run to their end before a cancel was seen.
    import threading
    import time
    from pvp.meshing.FTetWildMesher import MeshingCancelled
    vtk = pytest.importorskip("vtk")
    from vtkmodules.util.numpy_support import vtk_to_numpy
    s = vtk.vtkSphereSource()
    s.SetThetaResolution(150)
    s.SetPhiResolution(150)
    s.Update()
    V = vtk_to_numpy(s.GetOutput().GetPoints().GetData()).astype(np.float64)
    F = vtk_to_numpy(s.GetOutput().GetPolys().GetConnectivityArray()).reshape(-1, 3)
    m = FTetWildMesher()
    stages, out = [], {}

    def run():
        try:
            m.mesh(V, F, {"ideal_edge_length": 0.01}, progress=lambda st, *a: stages.append(st))
            out["r"] = "finished"
        except MeshingCancelled:
            out["r"] = "cancelled"
        out["t"] = time.monotonic()

    th = threading.Thread(target=run)
    th.start()
    deadline = time.monotonic() + 120
    while not any(st.startswith("Inserting") for st in stages) and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.3)
    t0 = time.monotonic()
    m.request_cancel()
    th.join()
    assert out["r"] == "cancelled"
    assert out["t"] - t0 < 1.0
