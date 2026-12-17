"""Controllers without a window: background jobs, QML properties and list
models, loading/saving through PreProcCtrl."""
import threading

import numpy as np
import pytest

from pvp.controllers.Jobs import Jobs
from pvp.controllers.list_models import RowListModel
from pvp.controllers.PreProcCtrl import PreProcCtrl
from pvp.controllers.SceneCtrl import SceneCtrl
from pvp.controllers.SelectionCtrl import SelectionCtrl
from pvp.model.mesh import Mesh
from pvp.model.project import Project


def write_binary_stl(path, vertices, triangles):
    rec = np.zeros(len(triangles), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["v"] = vertices[triangles]
    with open(path, "wb") as f:
        f.write(b"\0" * 80)
        f.write(np.uint32(len(triangles)).tobytes())
        f.write(rec.tobytes())


# --- Jobs --------------------------------------------------------------------

def test_job_runs_off_the_gui_thread_and_finishes_on_it(qapp, finish_jobs):
    jobs, threads, results, busy = Jobs(), [], [], []
    jobs.busyChanged.connect(lambda: busy.append(jobs.busy))

    def work():
        threads.append(threading.get_ident())
        return 42

    def done(result):
        threads.append(threading.get_ident())
        results.append(result)

    assert jobs.run("Working …", work, done)
    assert jobs.busy and jobs.message == "Working …"
    assert not jobs.run("Another", lambda: 0, results.append)   # one at a time
    finish_jobs(jobs)
    assert results == [42] and busy == [True, False] and jobs.message == ""
    assert threads[0] != threading.get_ident() and threads[1] == threading.get_ident()


def test_job_errors_are_reported(qapp, finish_jobs):
    jobs, failures, done = Jobs(), [], []
    jobs.failed.connect(lambda title, msg: failures.append((title, msg)))
    jobs.run("x", lambda: 1 / 0, done.append, error_title="Broken")
    finish_jobs(jobs)
    assert done == [] and failures == [("Broken", "division by zero")]

    def bad_done(_):
        raise ValueError("cannot apply")
    jobs.run("y", lambda: 1, bad_done)              # an error while applying, too
    finish_jobs(jobs)
    assert failures[-1] == ("Error", "cannot apply")


# --- RowListModel ------------------------------------------------------------

def test_row_model_resets_only_when_rows_change(qapp):
    m = RowListModel(["key", "label"], key="key")
    resets, changed, counts = [], [], []
    m.modelReset.connect(lambda: resets.append(1))
    m.dataChanged.connect(lambda a, b, roles=None: changed.append(a.row()))
    m.countChanged.connect(lambda: counts.append(m.count))

    m.set_rows([{"key": 1, "label": "a"}, {"key": 2, "label": "b"}])
    assert (len(resets), counts, m.rowCount()) == (1, [2], 2)
    assert m.roleNames()[m.roleNames().__iter__().__next__()] == b"key"

    m.set_rows([{"key": 1, "label": "a"}, {"key": 2, "label": "B"}])   # same rows, new data
    assert len(resets) == 1 and changed == [1]
    label_role = next(r for r, n in m.roleNames().items() if n == b"label")
    assert m.data(m.index(1), label_role) == "B"

    m.set_rows([{"key": 2, "label": "B"}])
    assert len(resets) == 2 and counts == [2, 1]


# --- Project.take_over -------------------------------------------------------

def test_take_over_keeps_the_partitions_object(unit_cube):
    P, T, F = unit_cube
    mine, events = Project(), []
    parts = mine.partitions
    parts.subscribe(lambda ids, listed: events.append((ids, listed)))
    mine.start("old", Mesh(vertices=P, triangles=F))
    parts.add("will be gone")

    theirs = Project()
    theirs.start("new", Mesh(vertices=P, triangles=F[:10]))
    pid = theirs.partitions.add("inlet")
    theirs.partitions.assign_faces([0, 1], pid)

    events.clear()
    mine.take_over(theirs)
    assert mine.partitions is parts and events            # listeners told
    assert mine.name == "new" and len(mine.surface.triangles) == 10
    assert [p.name for p in parts.all()] == ["inlet"] and list(parts.ids_per_cell()[:3]) == [pid, pid, 0]
    assert not parts.undo()                               # fresh history
    theirs.partitions.clear_faces([0])
    assert parts.ids_per_cell()[0] == pid                 # no shared state


# --- PreProcCtrl: loading and saving as jobs ---------------------------------

@pytest.fixture
def ctrl(qapp):
    project = Project()
    jobs = Jobs()
    scene = SceneCtrl(project.partitions)       # no VTK item: commands just queue up
    selection = SelectionCtrl(project, scene)
    c = PreProcCtrl(project, scene, selection, jobs)
    c.project, c.jobs, c.selection, c.failures = project, jobs, selection, []
    jobs.failed.connect(lambda title, msg: c.failures.append(msg))
    return c


def test_open_surface_in_the_background(ctrl, unit_cube, tmp_path, finish_jobs):
    P, T, F = unit_cube
    path = tmp_path / "cube.stl"
    write_binary_stl(path, P, F)
    sessions, loaded, angles = [], [], []
    ctrl.sessionChanged.connect(lambda: sessions.append(ctrl.canSaveProject))
    ctrl.selection.normalAngleChanged.connect(lambda: angles.append(1))

    assert not ctrl.canSaveProject and not ctrl.inputSummary["loaded"]
    assert ctrl.open_file("surface", str(path), 1.0, on_loaded=lambda: loaded.append(1))
    assert ctrl.project.surface is None and sessions == []   # nothing changes until it's read
    finish_jobs(ctrl.jobs)

    assert sessions == [True] and loaded == [1] and angles
    s = ctrl.inputSummary
    assert s["loaded"] and s["triangles"] == len(F) and s["closed"] and s["name"] == "cube.stl"
    assert ctrl.componentModel.count == 1 and ctrl.meshedComponentCount == 1
    assert not ctrl.canExportVolume


def test_partition_model_follows_the_partitions(ctrl, unit_cube):
    P, T, F = unit_cube
    ctrl.project.start("cube", Mesh(vertices=P, triangles=F))
    m = ctrl.partitionModel
    a = ctrl.createPartition("inlet")
    ctrl.createPartition("wall")
    assert [r["name"] for r in m.rows()] == ["inlet", "wall"]
    ctrl.selectPartition(a)
    assert [r["selected"] for r in m.rows()] == [True, False]
    assert m.rows()[0]["swatch"].startswith("#")
    ctrl.deletePartition(a)
    assert [r["name"] for r in m.rows()] == ["wall"]
    ctrl.undo()
    assert m.count == 2


def test_components_toggle(ctrl, two_cubes):
    V, T, F, _ = two_cubes
    ctrl.project.start("two", Mesh(vertices=V, triangles=F))
    ctrl.sessionChanged.emit()
    m, meshed = ctrl.componentModel, lambda: [r["meshed"] for r in ctrl.componentModel.rows()]
    assert m.count == 2 and meshed() == [True, True] and ctrl.meshedComponentCount == 2
    ctrl.setComponentMeshed(1, False)
    assert meshed() == [True, False] and ctrl.meshedComponentCount == 1
    ctrl.setAllComponentsMeshed(False)
    assert ctrl.meshedComponentCount == 0


def test_clicking_a_face_toggles_its_component(ctrl, two_cubes):
    V, T, F, _ = two_cubes
    ctrl.project.start("two", Mesh(vertices=V, triangles=F))
    ctrl.sessionChanged.emit()
    face = int(np.flatnonzero(ctrl.project.surface_components == 1)[0])
    meshed = lambda: [r["meshed"] for r in ctrl.componentModel.rows()]

    ctrl.face_clicked(face)                     # not on the Input Data tab: nothing
    assert meshed() == [True, True]
    ctrl.setComponentPickingEnabled(True)
    ctrl.face_clicked(face)
    assert meshed() == [True, False]
    ctrl.face_clicked(face)                     # unmeshed parts stay clickable
    assert meshed() == [True, True]
    ctrl.face_clicked(-1)
    assert meshed() == [True, True]


def test_hovering_previews_the_component(ctrl, two_cubes, monkeypatch):
    V, T, F, _ = two_cubes
    ctrl.project.start("two", Mesh(vertices=V, triangles=F))
    ctrl.sessionChanged.emit()
    labels = ctrl.project.surface_components
    previews = []
    monkeypatch.setattr(ctrl, "previewComponent", previews.append)
    face0, face1 = (int(np.flatnonzero(labels == i)[0]) for i in (0, 1))

    ctrl.face_hovered(face1)                    # not on the Input Data tab
    assert previews == []
    ctrl.setComponentPickingEnabled(True)
    ctrl.face_hovered(face1)
    ctrl.face_hovered(int(np.flatnonzero(labels == 1)[1]))   # same part: no new preview
    ctrl.face_hovered(face0)
    ctrl.face_hovered(-1)
    assert previews == [1, 0, -1]


def test_save_and_reopen_project(ctrl, unit_cube, tmp_path, finish_jobs):
    P, T, F = unit_cube
    ctrl.project.start("cube", Mesh(vertices=P, triangles=F))
    pid = ctrl.createPartition("inlet")
    ctrl.project.partitions.assign_faces([0, 1, 2], pid)
    saved = []
    ctrl.projectSaved.connect(saved.append)

    assert ctrl.saveProject(str(tmp_path / "p"))
    ctrl.project.partitions.clear_faces([0, 1, 2])        # edits after the snapshot don't leak in
    finish_jobs(ctrl.jobs)
    assert saved == [str(tmp_path / "p.pvp")] and ctrl.failures == []

    assert ctrl.open_file("project", saved[0])
    finish_jobs(ctrl.jobs)
    assert list(ctrl.project.partitions.ids_per_cell()[:4]) == [pid, pid, pid, 0]
    assert [r["name"] for r in ctrl.partitionModel.rows()] == ["inlet"]


def test_unreadable_file_keeps_the_project(ctrl, unit_cube, tmp_path, finish_jobs):
    P, T, F = unit_cube
    ctrl.project.start("cube", Mesh(vertices=P, triangles=F))
    surface = ctrl.project.surface
    bad = tmp_path / "bad.pvp"
    bad.write_bytes(b"not hdf5")
    assert ctrl.open_file("project", str(bad))
    finish_jobs(ctrl.jobs)
    assert len(ctrl.failures) == 1 and ctrl.project.surface is surface


def test_sizing_points_in_the_meshing_ctrl(ctrl, unit_cube, tmp_path, finish_jobs):
    from pvp.controllers.MeshingCtrl import MeshingCtrl
    P, T, F = unit_cube
    meshing = MeshingCtrl(ctrl.project, ctrl, SceneCtrl(ctrl.project.partitions))
    ctrl.project.start("cube", Mesh(vertices=P, triangles=F))
    ctrl.sessionChanged.emit()
    m = meshing.sizingPoints

    meshing.point_picked(0.0, 0.5, 0.5)            # not placing: ignored
    assert m.count == 0
    meshing.pointPlacing = True
    meshing.point_picked(0.0, 0.5, 0.5)
    meshing.addSizingPoint(1.0, 0.5, 0.5, 0.02)
    assert m.count == 2 and m.rows()[1]["size"] == pytest.approx(0.02)
    assert m.rows()[0]["size"] > 0                   # default: part of the global size
    assert not meshing.sizingPointsUniform
    assert meshing.sizingPointsSize == pytest.approx(0.02)       # the smallest
    meshing.setAllSizingPointSizes(0.03)
    assert meshing.sizingPointsUniform and [r["size"] for r in m.rows()] == [0.03, 0.03]
    meshing.addSizingPoint(0.5, 0.0, 0.5, 0.0)       # new points take the last size
    assert m.rows()[2]["size"] == pytest.approx(0.03)
    meshing.removeSizingPoint(2)
    meshing.setSizingPointSize(0, 0.05)
    meshing.sizingGrowth = 1.0                       # clamped
    assert meshing.sizingGrowth > 1.0
    key = m.rows()[1]["key"]
    meshing.removeSizingPoint(0)
    assert [r["key"] for r in m.rows()] == [key]

    # saved with the project and back after reopening
    assert ctrl.saveProject(str(tmp_path / "s"))
    finish_jobs(ctrl.jobs)
    meshing.clearSizingPoints()
    assert m.count == 0
    assert ctrl.open_file("project", str(tmp_path / "s.pvp"))
    finish_jobs(ctrl.jobs)
    assert m.count == 1 and m.rows()[0]["x"] == pytest.approx(1.0)
    assert ctrl.project.sizing_growth == meshing.sizingGrowth > 1.0


def test_quality_ctrl_follows_the_volume(ctrl, unit_cube):
    from types import SimpleNamespace
    from pvp.controllers.QualityCtrl import QualityCtrl
    from pvp.services import quality as quality_mod
    P, T, F = unit_cube
    quality = QualityCtrl(ctrl.project, ctrl, SceneCtrl(ctrl.project.partitions))
    ctrl.project.start("cube", Mesh(vertices=P, triangles=F))
    ctrl.sessionChanged.emit()
    assert not quality.available and not quality.computing   # surface only
    assert quality.histogram == [] and quality.summary == {}

    ctrl.take_mesh_result(SimpleNamespace(vertices=P, triangles=F, tetrahedra=T),
                          np.arange(len(F)))
    assert quality.computing
    quality.wait_idle()
    assert quality.available and not quality.computing
    s = quality.summary
    assert s["tets"] == len(T) and s["inverted"] == 0
    assert 0 < s["worst"] <= s["median"] < 90 and s["poorLimit"] == "< 5"
    bins = quality.histogram
    assert sum(b["count"] for b in bins) == len(T) and max(b["fraction"] for b in bins) == 1

    seen = []
    quality.summaryChanged.connect(lambda: seen.append(1))
    quality.measure = "scaled_jacobian"
    assert seen and quality.summary["poorLimit"] == "< 0.1"
    quality.measure = "nonsense"                       # ignored
    assert quality.measure == "scaled_jacobian"
    quality.colorByQuality = True

    # clicking histogram bins selects their tets, worst first
    bins = quality.histogram
    first = next(i for i, b in enumerate(bins) if b["count"] > 0)
    quality.clickBin(first, False)                     # highlight queues for the render thread
    assert (quality.selectedFrom, quality.selectedTo) == (first, first)
    assert quality.selectedCount == bins[first]["count"]
    ids = quality.selected_tets()
    sj = quality_mod.tet_metrics(np.asarray(P), np.asarray(T))["scaled_jacobian"]
    assert sj[ids[0]] == sj.min() and np.all(np.diff(sj[ids]) >= 0)
    last = max(i for i, b in enumerate(bins) if b["count"] > 0)
    quality.clickBin(last, True)                       # Shift: the range in between
    assert (quality.selectedFrom, quality.selectedTo) == (first, last)
    assert quality.selectedCount == len(T)
    quality.clickBin(last, False)                      # a single bin again
    quality.clickBin(last, False)                      # clicked again: cleared
    assert quality.selectedFrom == -1 and quality.selectedCount == 0
    quality.clickBin(first, False)
    quality.measure = "radius_ratio"                   # the bins mean something else now
    assert quality.selectedFrom == -1

    # the same volume again: nothing recomputed
    ctrl.sessionChanged.emit()
    assert not quality.computing and quality.available


def test_mesher_presets(qapp, unit_cube):
    """Medium = the schema defaults (a fresh tab shows "Medium"); presets are
    complete parameter sets scaled to the input surface."""
    from pvp.controllers.MeshingCtrl import MeshingCtrl
    from pvp.meshing.FTetWildMesher import FTetWildMesher
    P, T, F = unit_cube
    project = Project()
    scene = SceneCtrl(project.partitions)
    pre = PreProcCtrl(project, scene, SelectionCtrl(project, scene), Jobs())
    ctrl = MeshingCtrl(project, pre, scene)
    project.start("cube", Mesh(vertices=P * 10, triangles=F))
    pre.sessionChanged.emit()

    presets = {p["key"]: p["values"] for p in ctrl.presets}
    assert list(presets) == ["coarse", "medium", "fine"]
    schema = {s["name"]: s["default"] for s in ctrl.schema}
    assert presets["medium"] == pytest.approx(schema)
    d = project.surface.bbox_diagonal()
    assert presets["coarse"]["ideal_edge_length"] == pytest.approx(0.1 * d)
    assert (presets["fine"]["ideal_edge_length"] < presets["medium"]["ideal_edge_length"]
            < presets["coarse"]["ideal_edge_length"])
    names = {p.name for p in FTetWildMesher().param_schema(d)}
    assert all(set(v) == names for v in presets.values())
