"""PreProcCtrl.exportVolume: boundary-condition groups from the project's
partitions, written as a background job."""
import numpy as np
import ngsolve as ngs
import pytest

from pvp.controllers.Jobs import Jobs
from pvp.controllers.PreProcCtrl import PreProcCtrl
from pvp.model.mesh import Mesh
from pvp.model.project import Project


@pytest.fixture
def ctrl(unit_cube, qapp):
    P, T, F = unit_cube
    project = Project()
    jobs = Jobs()
    # export needs no scene
    c = PreProcCtrl(project, scene_ctrl=None, selection_ctrl=None, jobs=jobs)
    c.jobs = jobs
    c.errors = []
    jobs.failed.connect(lambda title, msg: c.errors.append(msg))
    assert not c.canExportVolume
    mesh = Mesh(vertices=P, triangles=F, tetrahedra=T)
    project.start("cube", mesh)
    project.set_volume(mesh, np.arange(len(F)))
    return c, project, P, F


def test_unassigned_faces_go_to_default(tmp_path, ctrl, finish_jobs):
    c, project, P, F = ctrl
    summaries = []
    c.exportSummaryChanged.connect(lambda: summaries.append(c.exportSummary))
    on_x0 = np.all(np.isclose(P[F][:, :, 0], 0.0), axis=1)
    project.partitions.assign_faces(np.flatnonzero(on_x0), project.partitions.add("inlet"))

    assert c.canExportVolume
    assert summaries and summaries[-1] == c.exportSummary   # notified on edits
    assert c.exportSummary["boundaries"] == 1
    assert c.exportSummary["unassigned"] == int((~on_x0).sum())

    path = tmp_path / "out"                       # suffix gets added
    written = []
    c.exported.connect(written.append)
    assert c.exportVolume(str(path), "vol", False)
    assert c.jobs.busy
    finish_jobs(c.jobs)
    assert written == [str(path) + ".vol"] and c.errors == []
    mesh = ngs.Mesh(str(path) + ".vol")
    assert set(mesh.GetBoundaries()) == {"inlet", "default"}
    assert ngs.Integrate(1, mesh, ngs.BND, definedon=mesh.Boundaries("inlet")) == pytest.approx(1.0)


def test_surface_mismatch_is_reported(tmp_path, ctrl):
    c, project, P, F = ctrl
    v = project.volume
    project.volume = Mesh(vertices=v.vertices, triangles=v.triangles[:-1], tetrahedra=v.tetrahedra)
    assert not c.exportVolume(str(tmp_path / "x.vol"), "vol", False)   # checked before starting
    assert len(c.errors) == 1 and "triangles" in c.errors[0]
    assert not (tmp_path / "x.vol").exists() and not c.jobs.busy
