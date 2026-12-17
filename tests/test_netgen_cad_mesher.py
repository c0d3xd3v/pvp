"""Netgen on the CAD geometry: one body per solid, conforming (glued) or per
body, boundaries transferred per CAD face, local sizes refine."""
import numpy as np
import pytest

occ = pytest.importorskip("netgen.occ")

from pvp.meshing.NetgenCadMesher import NetgenCadMesher
from pvp.services import multibody, project_ops


def tet_volume(V, T):
    a, b, c, d = (V[T[:, i]] for i in range(4))
    return np.einsum("ij,ij->i", b - a, np.cross(c - a, d - a)) / 6


def signed_volume(V, F):
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    return np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6


def distance_to_mapped_face(project, V, F, face_map):
    """Distance of each boundary centroid to the project CAD face its
    triangle was mapped to (the project surface is coarse: few triangles
    per face, so their centroids may be far away)."""
    import igl
    S, cad = project.surface, project.surface_cad_faces
    C = V[F].mean(axis=1)
    d = np.zeros(len(F))
    for f in np.unique(cad[face_map]):
        rows = np.flatnonzero(cad[face_map] == f)
        d[rows] = np.sqrt(igl.point_mesh_squared_distance(
            C[rows], S.vertices, S.triangles[cad == f])[0])
    return d


@pytest.fixture
def box_and_cylinder(tmp_path):
    """A 10 mm cube with a cylinder (r 3, h 5) standing on it, glued."""
    shape = occ.Glue([occ.Box((0, 0, 0), (10, 10, 10)),
                      occ.Cylinder((5, 5, 10), occ.Z, 3, 5)])
    path = tmp_path / "parts.step"
    shape.WriteStep(str(path))
    return project_ops.read_cad_project(str(path))


def run(project, mode=multibody.CONFORMING, meshed=None, points=(), **params):
    mesher = NetgenCadMesher()
    p = dict(mesher.presets(project.surface.bbox_diagonal())[1][2])     # Medium
    p.update(params)
    if meshed is not None:
        project.meshed_components[:] = meshed
    bodies = multibody.body_faces(project.surface_components, project.meshed_components)
    s = project.surface
    return mesher.mesh_cad(project.source_name, project.source_bytes, s.vertices, s.triangles,
                           project.surface_components, project.surface_cad_faces, bodies, p,
                           mode, sizing_points=points), bodies


def body_volume(project, label):
    s = project.surface
    return signed_volume(s.vertices, s.triangles[project.surface_components == label])


def test_conforming_two_bodies(box_and_cylinder):
    project = box_and_cylinder
    (result, face_map, regions), bodies = run(project)
    V, T, F = result.vertices, result.tetrahedra, result.triangles
    vol = tet_volume(V, T)
    assert np.all(vol > 0)
    assert vol.sum() == pytest.approx(1000 + np.pi * 9 * 5, rel=5e-3)
    # each region holds the volume of its body
    for label, _ in bodies:
        assert vol[regions == label].sum() == pytest.approx(body_volume(project, label), rel=2e-2)
    # outer surface only, closed and outward; boundary triangles are tet faces
    assert signed_volume(V, F) == pytest.approx(vol.sum(), rel=1e-9)
    multibody.boundary_regions(T, regions, F)
    # shared nodes: one connected mesh
    assert len(np.unique(T)) == len(V)
    # every boundary triangle takes an input triangle of the same CAD face
    # lying on it
    cad = project.surface_cad_faces[face_map]
    S = project.surface
    assert distance_to_mapped_face(project, V, F, face_map).max() < 0.2
    # all CAD faces but the contact disc (z = 10, r <= 3), which is interior
    # now; the STEP round trip may have split it into one face per solid
    C = S.vertices[S.triangles].mean(axis=1)
    disc = (np.abs(C[:, 2] - 10) < 1e-9) & (np.hypot(C[:, 0] - 5, C[:, 1] - 5) < 3)
    contact = set(np.unique(project.surface_cad_faces[disc]))
    others = set(np.unique(project.surface_cad_faces[~disc]))
    assert contact and set(np.unique(cad)) == others - contact
    assert result.runs and result.runs[0]["tets"] == len(T)
    assert NetgenCadMesher.run_summary(result.runs).startswith("Netgen:")


def test_per_body_duplicates_contact_nodes(box_and_cylinder):
    (result, face_map, regions), bodies = run(box_and_cylinder, mode=multibody.PER_BODY)
    assert len(result.runs) == 2
    assert set(np.unique(regions)) == {b for b, _ in bodies}
    # contact faces stay boundary faces: the surface encloses both bodies twice there
    vol = tet_volume(result.vertices, result.tetrahedra)
    assert np.all(vol > 0)
    assert signed_volume(result.vertices, result.triangles) == pytest.approx(vol.sum(), rel=1e-9)


def test_only_checked_solid(box_and_cylinder):
    project = box_and_cylinder
    small = min((0, 1), key=lambda c: body_volume(project, c))
    meshed = np.zeros(2, dtype=bool)
    meshed[small] = True
    (result, face_map, regions), _ = run(project, meshed=meshed)
    assert regions is None
    assert tet_volume(result.vertices, result.tetrahedra).sum() == pytest.approx(
        np.pi * 9 * 5, rel=2e-2)
    assert np.all(project.surface_components[face_map] == small)


def test_sizing_point_refines(box_and_cylinder):
    project = box_and_cylinder
    corner = np.array([0.0, 0.0, 0.0])

    def edge_near(result):
        V, T = result.vertices, result.tetrahedra
        E = np.vstack([T[:, [i, j]] for i, j in ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3))])
        near = np.linalg.norm(V[E].mean(axis=1) - corner, axis=1) < 1.5
        return np.linalg.norm(V[E[near, 0]] - V[E[near, 1]], axis=1).mean()

    (plain, _, _), _ = run(project, ideal_edge_length=2.0)
    (fine, _, _), _ = run(project, points=[(corner, 0.25)], ideal_edge_length=2.0)
    assert edge_near(fine) < 0.6 * edge_near(plain)
    assert len(fine.tetrahedra) > len(plain.tetrahedra)


def test_components_must_be_the_solids(box_and_cylinder):
    """A project whose labels aren't the solid order (older pvp: by size)
    fails instead of meshing the wrong solid."""
    project = box_and_cylinder
    project.set_components(1 - project.surface_components)
    with pytest.raises(ValueError, match="open the STEP/IGES file again"):
        run(project)


def test_ftetwild_meshes_a_fine_surface_of_the_cad(box_and_cylinder):
    """fTetWild on STEP input: Netgen's fine surface mesh first, regions =
    solids, boundary mapped onto the project surface per CAD face."""
    pytest.importorskip("pyFloatTetwildWrapper")
    from pvp.meshing.FTetWildMesher import FTetWildMesher
    from pvp.services import cad_input
    project = box_and_cylinder
    s = project.surface
    bodies = multibody.body_faces(project.surface_components, project.meshed_components)
    mesher = FTetWildMesher()
    params = {p.name: p.default for p in mesher.param_schema(s.bbox_diagonal())}
    params["ideal_edge_length"] = 2.0
    result, face_map, regions = cad_input.mesh_fine(
        mesher, project.source_name, project.source_bytes, s.vertices, s.triangles,
        project.surface_components, project.surface_cad_faces, bodies, params,
        multibody.CONFORMING, 5.0)
    V, T, F = result.vertices, result.tetrahedra, result.triangles
    vol = tet_volume(V, T)
    assert vol.sum() == pytest.approx(1000 + np.pi * 9 * 5, rel=1e-2)
    assert len(face_map) == len(F)
    for label, _ in bodies:
        assert vol[regions == label].sum() == pytest.approx(body_volume(project, label), rel=3e-2)
    assert distance_to_mapped_face(project, V, F, face_map).max() < 0.2
    c_new = V[F].mean(axis=1)
    # the cylinder's mantle maps onto the mantle
    r = np.hypot(c_new[:, 0] - 5, c_new[:, 1] - 5)
    mantle = (c_new[:, 2] > 10.5) & (c_new[:, 2] < 14.5) & (r > 2.5)
    assert len(np.unique(project.surface_cad_faces[face_map[mantle]])) == 1


def test_presets_cover_schema():
    m = NetgenCadMesher()
    names = {p.name for p in m.param_schema(100.0)}
    presets = m.presets(100.0)
    assert [k for k, _, _ in presets] == ["coarse", "medium", "fine"]
    assert all(set(v) == names for _, _, v in presets)
    medium = presets[1][2]
    assert medium == pytest.approx({p.name: p.default for p in m.param_schema(100.0)})


_keep = []


def test_controller_offers_and_runs_netgen_for_cad(qapp, box_and_cylinder):
    """STEP input: Netgen (CAD) is offered and preselected, a run puts the
    volume into the project; STL input only offers fTetWild."""
    import time
    from pvp.controllers.Jobs import Jobs
    from pvp.controllers.MeshingCtrl import MeshingCtrl
    from pvp.controllers.PreProcCtrl import PreProcCtrl
    from pvp.controllers.SceneCtrl import SceneCtrl
    from pvp.controllers.SelectionCtrl import SelectionCtrl
    from pvp.model.project import Project

    project = Project()
    scene = SceneCtrl(project.partitions)
    pre = PreProcCtrl(project, scene, SelectionCtrl(project, scene), Jobs())
    ctrl = MeshingCtrl(project, pre, scene)
    # Qt objects outlive the test: the worker thread's `destroyed` signal must
    # not reach a collected controller
    _keep.append((project, scene, pre, ctrl))
    assert ctrl.meshers == ["FloatTetwild"]

    project.take_over(box_and_cylinder)
    pre.sessionChanged.emit()
    assert ctrl.meshers == ["FloatTetwild", "Netgen (CAD)"]
    assert ctrl.mesher == "Netgen (CAD)" and not ctrl.usesSizingGrowth
    # the user's choice survives other session changes
    ctrl.mesher = "FloatTetwild"
    pre.sessionChanged.emit()
    assert ctrl.mesher == "FloatTetwild"
    # fTetWild on STEP input: the accuracy of its fine CAD surface mesh
    assert "cad_curvature_safety" in [p["name"] for p in ctrl.schema]
    ctrl.mesher = "Netgen (CAD)"

    values = {p["key"]: p["values"] for p in ctrl.presets}["coarse"]
    done = []
    ctrl.meshingFinished.connect(done.append)
    assert ctrl.runMesher(values)
    t0 = time.monotonic()
    while not done and time.monotonic() - t0 < 120:
        qapp.processEvents()
        time.sleep(0.02)
    assert done == [True]
    # the thread's quit() is a separate queued call: a QThread still running
    # at interpreter exit aborts the process ("Destroyed while thread is
    # still running")
    from PySide6.QtCore import QCoreApplication, QEvent
    while ctrl.running and time.monotonic() - t0 < 120:
        qapp.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        time.sleep(0.02)
    assert not ctrl.running
    assert project.volume is not None and len(project.volume.tetrahedra) > 0
    assert project.mesher_name == "Netgen (CAD)"
    assert ctrl.runSummary.startswith("Netgen:")
    assert len(project.volume_face_map) == len(project.volume.triangles)

    # triangles only: no CAD mesher
    from pvp.model.mesh import Mesh
    s = box_and_cylinder.surface
    project.start("plain", Mesh(vertices=s.vertices, triangles=s.triangles))
    pre.sessionChanged.emit()
    assert ctrl.meshers == ["FloatTetwild"] and ctrl.mesher == "FloatTetwild"
    assert "cad_curvature_safety" not in [p["name"] for p in ctrl.schema]


def test_terminate_stops_a_running_netgen_mesh(tmp_path):
    # Netgen's terminate flag (set by MeshingCtrl.cancelMesher) ends a long
    # CAD surface mesh within a fraction of a second; cleared again, the next
    # mesh runs normally.
    import threading
    import time
    from pvp.fileio.readers import read_cad_fine
    from pvp.meshing import netgen_stop
    shape = occ.Box((0, 0, 0), (100, 100, 20))
    for i in range(6):
        for j in range(6):
            shape = shape - occ.Cylinder(occ.Pnt(8 + i * 16, 8 + j * 16, -1), occ.Z, r=3, h=30)
    path = tmp_path / "plate.step"
    shape.WriteStep(str(path))

    assert netgen_stop.set_terminate(False)
    out = {}

    def run_fine():
        try:
            read_cad_fine(str(path), 12.0)      # minutes when not stopped
            out["r"] = "finished"
        except Exception:
            out["r"] = "stopped"
        out["t"] = time.monotonic()

    th = threading.Thread(target=run_fine)
    th.start()
    time.sleep(0.5)
    t0 = time.monotonic()
    netgen_stop.set_terminate(True)
    th.join(30)
    netgen_stop.set_terminate(False)
    assert not th.is_alive()
    assert out["t"] - t0 < 2.0

    small = tmp_path / "box.step"
    occ.Box((0, 0, 0), (10, 10, 10)).WriteStep(str(small))
    surface, faces, solids = read_cad_fine(str(small), 2.0)
    assert len(surface.triangles) > 0
