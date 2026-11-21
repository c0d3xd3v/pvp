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
